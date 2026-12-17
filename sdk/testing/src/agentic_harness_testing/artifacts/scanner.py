"""Local-only discovery and validation of production artifact definitions."""

from __future__ import annotations

import glob
import hashlib
import json
import re
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from agentic_harness_testing.artifacts.contracts import (
    ArtifactFinding,
    ArtifactInventory,
    ArtifactKind,
    ArtifactRecord,
    BuildspecPhase,
    GeneratedCopySource,
)

_DOCKERFILE_PATTERN = re.compile(r"^Dockerfile(?:\..+)?$", re.IGNORECASE)
_BUILDSPEC_PATTERN = re.compile(r"^buildspec.*\.(?:yaml|yml)$", re.IGNORECASE)
_DOCKER_INSTRUCTION = re.compile(r"^([A-Za-z]+)\s+(.*)$", re.DOTALL)
_YAML_KEY = re.compile(r"^([A-Za-z0-9_.-]+)\s*:\s*(.*)$")
_DEFAULT_EXCLUDED_DIRECTORIES = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".venv",
        "__pycache__",
        "build",
        "dist",
        "node_modules",
        "site-packages",
    }
)


@dataclass(frozen=True, slots=True)
class _LogicalLine:
    number: int
    text: str


@dataclass(slots=True)
class _DockerStage:
    parent: str
    name: str | None
    command: str | None = None


class ArtifactParityScanner:
    """Discover and statically certify deployable repository artifacts."""

    def __init__(
        self,
        repository_root: Path,
        *,
        entrypoint_exemptions: Mapping[str, str] | None = None,
        generated_copy_sources: Mapping[str, Mapping[str, str]] | None = None,
        excluded_directories: Sequence[str] = (),
    ) -> None:
        root = repository_root.resolve()
        if not root.is_dir():
            raise ValueError(f"repository root is not a directory: {repository_root}")
        self._root = root
        self._exemptions = self._normalize_exemptions(entrypoint_exemptions or {})
        self._generated_copy_sources = self._normalize_generated_sources(
            generated_copy_sources or {}
        )
        self._excluded = _DEFAULT_EXCLUDED_DIRECTORIES | frozenset(excluded_directories)

    def scan(self) -> ArtifactInventory:
        """Return a deterministic inventory without executing artifacts."""

        records = [
            self._scan_path(path)
            for path in sorted(
                self._discover(),
                key=lambda item: item.relative_to(self._root).as_posix(),
            )
        ]
        return ArtifactInventory(artifacts=tuple(records))

    def _discover(self) -> list[Path]:
        discovered: list[Path] = []
        for path in self._root.rglob("*"):
            if not path.is_file():
                continue
            relative = path.relative_to(self._root)
            if any(part in self._excluded for part in relative.parts[:-1]):
                continue
            if _DOCKERFILE_PATTERN.fullmatch(path.name) or _BUILDSPEC_PATTERN.fullmatch(path.name):
                discovered.append(path)
        return discovered

    def _scan_path(self, path: Path) -> ArtifactRecord:
        if _DOCKERFILE_PATTERN.fullmatch(path.name):
            return self._scan_dockerfile(path)
        return self._scan_buildspec(path)

    def _scan_dockerfile(self, path: Path) -> ArtifactRecord:
        relative = path.relative_to(self._root).as_posix()
        content = path.read_text(encoding="utf-8")
        findings: list[ArtifactFinding] = []
        stages: list[_DockerStage] = []
        named_stages: dict[str, _DockerStage] = {}
        copy_sources: set[str] = set()
        generated_sources: set[GeneratedCopySource] = set()

        for logical in _logical_docker_lines(content):
            match = _DOCKER_INSTRUCTION.match(logical.text)
            if match is None:
                continue
            instruction, argument = match.groups()
            instruction = instruction.upper()
            if instruction == "FROM":
                stage = _parse_stage(argument)
                stages.append(stage)
                if stage.name is not None:
                    named_stages[stage.name.casefold()] = stage
                continue
            if not stages:
                continue
            if instruction in {"ENTRYPOINT", "CMD"}:
                stages[-1].command = instruction
            elif instruction == "COPY":
                sources, generated, copy_findings = self._docker_copy_sources(
                    relative,
                    argument,
                    line=logical.number,
                )
                copy_sources.update(sources)
                generated_sources.update(generated)
                findings.extend(copy_findings)

        exemption = self._exemptions.get(relative)
        command = _effective_final_command(stages, named_stages)
        if command is None and exemption is None:
            findings.append(
                ArtifactFinding(
                    code="docker-command-missing",
                    message="final image has no explicit ENTRYPOINT or CMD",
                )
            )

        return ArtifactRecord(
            kind=ArtifactKind.DOCKERFILE,
            path=relative,
            source_digest=_digest(content),
            findings=tuple(sorted(findings)),
            command=command,
            exemption_reason=exemption,
            local_copy_sources=tuple(sorted(copy_sources)),
            generated_copy_sources=tuple(sorted(generated_sources)),
        )

    def _docker_copy_sources(
        self,
        dockerfile: str,
        argument: str,
        *,
        line: int,
    ) -> tuple[
        tuple[str, ...],
        tuple[GeneratedCopySource, ...],
        tuple[ArtifactFinding, ...],
    ]:
        try:
            sources, copied_from_stage = _parse_copy_argument(argument)
        except (ValueError, json.JSONDecodeError) as error:
            return (
                (),
                (),
                (
                    ArtifactFinding(
                        code="docker-copy-invalid",
                        message=f"COPY arguments cannot be parsed: {error}",
                        line=line,
                    ),
                ),
            )
        if copied_from_stage:
            return (), (), ()

        findings: list[ArtifactFinding] = []
        normalized: list[str] = []
        generated: list[GeneratedCopySource] = []
        for source in sources:
            normalized.append(source)
            source_findings = self._validate_copy_source(source, line=line)
            generated_key = Path(source).as_posix()
            if source_findings and generated_key in self._generated_copy_sources.get(
                dockerfile, {}
            ):
                generated.append(
                    GeneratedCopySource(
                        source=source,
                        reason=self._generated_copy_sources[dockerfile][generated_key],
                    )
                )
                continue
            findings.extend(source_findings)
        return tuple(normalized), tuple(generated), tuple(findings)

    def _validate_copy_source(
        self,
        source: str,
        *,
        line: int,
    ) -> list[ArtifactFinding]:
        if "$" in source:
            return [
                ArtifactFinding(
                    code="docker-copy-dynamic",
                    message=f"local COPY source cannot be statically resolved: {source}",
                    line=line,
                )
            ]
        candidate = Path(source)
        if candidate.is_absolute() or ".." in candidate.parts:
            return [
                ArtifactFinding(
                    code="docker-copy-unsafe",
                    message=f"local COPY source escapes the repository root: {source}",
                    line=line,
                )
            ]

        pattern = str(self._root / source)
        matches = [Path(match) for match in glob.glob(pattern, recursive=True)]
        safe_matches = []
        for match in matches:
            try:
                match.resolve().relative_to(self._root)
            except ValueError:
                continue
            safe_matches.append(match)
        if safe_matches:
            return []
        return [
            ArtifactFinding(
                code="docker-copy-missing",
                message=f"local COPY source does not exist: {source}",
                line=line,
            )
        ]

    def _scan_buildspec(self, path: Path) -> ArtifactRecord:
        relative = path.relative_to(self._root).as_posix()
        content = path.read_text(encoding="utf-8")
        phases, findings = _parse_buildspec_phases(content)
        return ArtifactRecord(
            kind=ArtifactKind.CODEBUILD_BUILDSPEC,
            path=relative,
            source_digest=_digest(content),
            findings=tuple(sorted(findings)),
            phases=tuple(phases),
        )

    @staticmethod
    def _normalize_exemptions(exemptions: Mapping[str, str]) -> dict[str, str]:
        normalized: dict[str, str] = {}
        for raw_path, raw_reason in exemptions.items():
            path = Path(raw_path)
            reason = raw_reason.strip()
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"unsafe Docker command exemption path: {raw_path}")
            if not reason:
                raise ValueError(f"Docker command exemption requires a reason: {raw_path}")
            normalized[path.as_posix()] = reason
        return normalized

    @staticmethod
    def _normalize_generated_sources(
        generated_sources: Mapping[str, Mapping[str, str]],
    ) -> dict[str, dict[str, str]]:
        normalized: dict[str, dict[str, str]] = {}
        for raw_dockerfile, sources in generated_sources.items():
            dockerfile = Path(raw_dockerfile)
            if dockerfile.is_absolute() or ".." in dockerfile.parts:
                raise ValueError(f"unsafe generated-source Dockerfile path: {raw_dockerfile}")
            normalized_sources: dict[str, str] = {}
            for raw_source, raw_reason in sources.items():
                source = Path(raw_source)
                reason = raw_reason.strip()
                if source.is_absolute() or ".." in source.parts:
                    raise ValueError(f"unsafe generated COPY source: {raw_source}")
                if not reason:
                    raise ValueError(
                        f"generated COPY source requires a preparation reason: {raw_source}"
                    )
                normalized_sources[source.as_posix()] = reason
            normalized[dockerfile.as_posix()] = normalized_sources
        return normalized


def _logical_docker_lines(content: str) -> tuple[_LogicalLine, ...]:
    lines: list[_LogicalLine] = []
    pending: list[str] = []
    start = 0
    for number, raw in enumerate(content.splitlines(), start=1):
        stripped = raw.strip()
        if not pending and (not stripped or stripped.startswith("#")):
            continue
        if not pending:
            start = number
        continued = stripped.endswith("\\")
        pending.append(stripped[:-1].rstrip() if continued else stripped)
        if not continued:
            lines.append(_LogicalLine(number=start, text=" ".join(pending)))
            pending = []
    if pending:
        lines.append(_LogicalLine(number=start, text=" ".join(pending)))
    return tuple(lines)


def _parse_stage(argument: str) -> _DockerStage:
    tokens = shlex.split(argument, comments=False, posix=True)
    while tokens and tokens[0].startswith("--"):
        tokens.pop(0)
    parent = tokens[0] if tokens else ""
    name = None
    if len(tokens) >= 3 and tokens[-2].casefold() == "as":
        name = tokens[-1]
    return _DockerStage(parent=parent, name=name)


def _effective_final_command(
    stages: Sequence[_DockerStage],
    named_stages: Mapping[str, _DockerStage],
) -> str | None:
    if not stages:
        return None
    stage = stages[-1]
    visited: set[str] = set()
    while stage.command is None:
        parent = stage.parent.casefold()
        if parent in visited or parent not in named_stages:
            return None
        visited.add(parent)
        stage = named_stages[parent]
    return stage.command


def _parse_copy_argument(argument: str) -> tuple[tuple[str, ...], bool]:
    tokens = shlex.split(argument, comments=False, posix=True)
    copied_from_stage = False
    while tokens and tokens[0].startswith("--"):
        option = tokens.pop(0)
        name, separator, _value = option.partition("=")
        if name.casefold() == "--from":
            copied_from_stage = True
        if not separator and name.casefold() in {"--from", "--chown", "--chmod", "--exclude"}:
            if not tokens:
                raise ValueError(f"{name} requires a value")
            tokens.pop(0)

    remainder = argument
    if argument.lstrip().startswith("["):
        values = json.loads(argument)
        if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
            raise ValueError("JSON COPY form must be an array of strings")
        tokens = values
    elif "[" in remainder and remainder.lstrip().startswith("--"):
        json_start = remainder.find("[")
        values = json.loads(remainder[json_start:])
        if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
            raise ValueError("JSON COPY form must be an array of strings")
        tokens = values

    if len(tokens) < 2:
        raise ValueError("COPY requires at least one source and one destination")
    return tuple(tokens[:-1]), copied_from_stage


def _parse_buildspec_phases(
    content: str,
) -> tuple[tuple[BuildspecPhase, ...], tuple[ArtifactFinding, ...]]:
    structural = _yaml_structural_lines(content)
    nonempty_blocks = _nonempty_block_scalars(content)
    phases_line: tuple[int, int, int, str] | None = None
    for index, (indent, number, text) in enumerate(structural):
        parsed = _yaml_key(text)
        if indent == 0 and parsed is not None and parsed[0] == "phases":
            phases_line = (index, indent, number, parsed[1].strip())
            break
    if phases_line is None:
        return (), (
            ArtifactFinding(
                code="buildspec-phases-missing",
                message="buildspec must declare a non-empty top-level phases mapping",
            ),
        )

    phases_index, phases_indent, phases_number, phases_inline = phases_line
    if phases_inline:
        return (), (
            ArtifactFinding(
                code="buildspec-phases-empty"
                if _empty_yaml_value(phases_inline)
                else "buildspec-phases-invalid",
                message="buildspec phases must be a non-empty mapping",
                line=phases_number,
            ),
        )
    body = []
    for item in structural[phases_index + 1 :]:
        if item[0] <= phases_indent:
            break
        body.append(item)
    key_lines = [item for item in body if _yaml_key(item[2]) is not None]
    if not key_lines:
        return (), (
            ArtifactFinding(
                code="buildspec-phases-empty",
                message="buildspec phases mapping is empty",
                line=phases_number,
            ),
        )

    phase_indent = min(item[0] for item in key_lines)
    phase_headers = [
        (index, item)
        for index, item in enumerate(body)
        if item[0] == phase_indent and _yaml_key(item[2]) is not None
    ]
    if not phase_headers:
        return (), (
            ArtifactFinding(
                code="buildspec-phases-empty",
                message="buildspec phases mapping is empty",
                line=phases_number,
            ),
        )

    phases: list[BuildspecPhase] = []
    findings: list[ArtifactFinding] = []
    for header_position, (body_index, header) in enumerate(phase_headers):
        phase_name, inline = _yaml_key(header[2]) or ("", "")
        next_index = (
            phase_headers[header_position + 1][0]
            if header_position + 1 < len(phase_headers)
            else len(body)
        )
        section = body[body_index + 1 : next_index]
        if inline:
            findings.append(
                ArtifactFinding(
                    code="buildspec-phase-invalid",
                    message=f"phase {phase_name!r} must be a mapping with commands",
                    line=header[1],
                )
            )
            phases.append(BuildspecPhase(name=phase_name, command_count=0))
            continue
        command_count, command_line = _phase_command_count(
            section,
            header[0],
            nonempty_blocks=nonempty_blocks,
        )
        phases.append(BuildspecPhase(name=phase_name, command_count=command_count))
        if command_line is None:
            findings.append(
                ArtifactFinding(
                    code="buildspec-commands-missing",
                    message=f"phase {phase_name!r} must declare commands",
                    line=header[1],
                )
            )
        elif command_count == 0:
            findings.append(
                ArtifactFinding(
                    code="buildspec-commands-empty",
                    message=f"phase {phase_name!r} commands must not be empty",
                    line=command_line,
                )
            )
    return tuple(phases), tuple(findings)


def _phase_command_count(
    section: Sequence[tuple[int, int, str]],
    phase_indent: int,
    *,
    nonempty_blocks: frozenset[int],
) -> tuple[int, int | None]:
    for index, (indent, number, text) in enumerate(section):
        parsed = _yaml_key(text)
        if indent <= phase_indent or parsed is None or parsed[0] != "commands":
            continue
        inline = parsed[1].strip()
        if inline:
            if _empty_yaml_value(inline):
                return 0, number
            return 1, number
        count = 0
        for child_indent, child_number, child_text in section[index + 1 :]:
            if child_indent <= indent:
                break
            if not child_text.startswith("-"):
                continue
            command = child_text[1:].strip()
            if command in {"|", ">", "|-", ">-", "|+", ">+"}:
                count += child_number in nonempty_blocks
            elif command and not _empty_yaml_value(command):
                count += 1
        return count, number
    return 0, None


def _yaml_structural_lines(content: str) -> tuple[tuple[int, int, str], ...]:
    result: list[tuple[int, int, str]] = []
    block_indent: int | None = None
    for number, raw in enumerate(content.splitlines(), start=1):
        expanded = raw.expandtabs(2)
        left_stripped = expanded.lstrip()
        stripped = _strip_yaml_comment(left_stripped).rstrip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(expanded) - len(left_stripped)
        if block_indent is not None:
            if indent > block_indent:
                continue
            block_indent = None
        result.append((indent, number, stripped))
        if stripped.endswith(("|", ">", "|-", ">-", "|+", ">+")):
            block_indent = indent
    return tuple(result)


def _nonempty_block_scalars(content: str) -> frozenset[int]:
    raw_lines = content.splitlines()
    nonempty: set[int] = set()
    for index, raw in enumerate(raw_lines):
        expanded = raw.expandtabs(2)
        stripped = _strip_yaml_comment(expanded.lstrip()).rstrip()
        if not stripped.endswith(("|", ">", "|-", ">-", "|+", ">+")):
            continue
        indent = len(expanded) - len(expanded.lstrip())
        for child in raw_lines[index + 1 :]:
            child_expanded = child.expandtabs(2)
            child_stripped = child_expanded.lstrip()
            if not child_stripped:
                continue
            child_indent = len(child_expanded) - len(child_stripped)
            if child_indent <= indent:
                break
            if not child_stripped.startswith("#"):
                nonempty.add(index + 1)
                break
    return frozenset(nonempty)


def _strip_yaml_comment(value: str) -> str:
    quote: str | None = None
    escaped = False
    for index, character in enumerate(value):
        if escaped:
            escaped = False
            continue
        if character == "\\" and quote == '"':
            escaped = True
            continue
        if character in {"'", '"'}:
            if quote is None:
                quote = character
            elif quote == character:
                quote = None
            continue
        if character == "#" and quote is None and (index == 0 or value[index - 1].isspace()):
            return value[:index]
    return value


def _empty_yaml_value(value: str) -> bool:
    return value.strip().casefold() in {
        "",
        "[]",
        "{}",
        "null",
        "~",
        "''",
        '""',
    }


def _yaml_key(text: str) -> tuple[str, str] | None:
    match = _YAML_KEY.fullmatch(text)
    return match.groups() if match is not None else None


def _digest(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()
