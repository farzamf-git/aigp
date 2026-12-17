"""The single-owner registry: every policy or live value has exactly one owner (owner rule, plan section 24.5).

``apps/console/infra/config/value-owners.yaml`` names, per value, the owning plane, the owner file and key path, and
the places allowed to hold it too (each with the derivation or the equality test that pins it). The values
themselves are read from the owner at check time, never copied into the registry. ``scan`` reads every tracked text
file of this repository and of each use-case kit checkout np.toml [[use_cases]] names (when present) and reports each file that
holds a literal copy of an owned value outside its owner and its allowed locations. tests/unit/test_value_owners.py
compares the result with ``value-owners-baseline.yaml`` (ratchet: a new copy fails, a fixed copy fails until its
baseline line is removed).

``python apps/console/infra/tools/value_owners.py scan`` prints the current findings, one ``<value>:<path>`` per line.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import importlib.util
import json
import re
import subprocess
import sys
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

ROOT = Path(__file__).resolve().parents[4]
REGISTRY = ROOT / "apps/console/infra/config/value-owners.yaml"
BASELINE = ROOT / "apps/console/infra/config/value-owners-baseline.yaml"
ENVIRONMENT = ROOT / "apps/console/infra/config/np.toml"  # its [[use_cases]] name the kit checkouts
# Prose and generated or binary files are not owners or copies of a policy value; the docs freshness tests own them.
SKIP_SUFFIXES = (".md", ".html", ".drawio", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".woff",
                 ".woff2", ".lock", ".zip", ".gz", ".pyc")
SKIP_PATHS = ("docs/*", "*/package-lock.json", "tools/platform_planes/*")
LIVE = "live-state:"
LIVE_SCHEMA = ROOT / "apps/console/infra/config/live-state.schema.json"
_FROZEN = ConfigDict(frozen=True, extra="forbid")


class RegistryError(ValueError):
    """The registry, an owner file or an owner key path is wrong (fail closed)."""


class Location(BaseModel):
    """A repository path (fnmatch globs allowed); ``<label>:<path>`` is in a use-case kit checkout (the repository
    name, e.g. ``onboarding-agent:kit/manifest.yaml``; use_cases.checkouts) and
    ``live-state:<dotted path>`` is a live-state register record (live_state.py, never committed)."""

    model_config = _FROZEN
    path: str = Field(min_length=1)
    # The path glob is one versioned owner (e.g. np-hub-v*.json): values come from its highest version only.
    versioned: bool = False

    @property
    def repo(self) -> str:
        if self.path.startswith(LIVE):
            return "live-state"
        named = re.match(r"([A-Za-z0-9_.*-]+):", self.path)  # "*:" is any kit checkout
        return named[1] if named else "."

    @property
    def relative(self) -> str:
        return self.path.removeprefix(LIVE) if self.repo == "live-state" else self.path.removeprefix(f"{self.repo}:")


class Owner(Location):
    # Dotted key into the owner (TOML, JSON or YAML; a .py or .ts constant name). Empty: the owner is code or a
    # whole file. "*" is every item, "*[field=value]" every item whose field equals value, "@keys" a mapping's keys;
    # quote a key that holds dots.
    key: str = ""
    # The owner-to-be does not hold the value yet; its copies stay in the baseline until it does.
    pending: bool = False


class Source(Location):
    """Where the gate reads the literal from. At the owner it is the owner; anywhere else that file is a copy."""

    key: str = Field(min_length=1)
    # Optional regex: group 1 of each value is what copies hold (e.g. "value:200" -> 200).
    extract: str | None = None
    # Regexes a copy matches, with {value} and {key} (the last key name) filled in, escaped, or {sequence} (every
    # value in owner order). Default: the value as a whole token. Used where the bare value (7, Delete, us-west-2)
    # is too common to mean a copy.
    contexts: tuple[str, ...] = ()
    min_length: int = 1


class Derivation(Location):
    mechanism: Literal["derived", "equality-test"]
    # The code that derives the value there, or the test that pins it equal to the owner.
    by: str = Field(min_length=1)


class Entry(BaseModel):
    model_config = _FROZEN
    id: str = Field(pattern=r"^[a-z0-9-]+$")
    category: str
    plane: str
    what: str = Field(min_length=1)
    owner: Owner
    # "file": copies are files with the owner file's name (whole-file policies such as Guard rules). "shape": copies
    # are files outside the owner and allowed places where ``pattern`` matches (any account ID, not one value; T9.8).
    scan: Literal["value", "file", "shape"] = "value"
    pattern: str | None = None
    values: tuple[Source, ...] = ()
    # Where to look (globs); default everywhere.
    scope: tuple[str, ...] = ()
    allowed: tuple[Derivation, ...] = ()

    @model_validator(mode="after")
    def _shape(self) -> Entry:
        if self.scan == "file" and (self.values or self.owner.key or self.owner.pending):
            raise ValueError(f"{self.id}: scan 'file' takes a present owner file and no values")
        if (self.scan == "shape") != bool(self.pattern):
            raise ValueError(f"{self.id}: scan 'shape' and a pattern go together")
        # A derived value no file holds (routes, stage stack names) has only its deriving code as owner.
        if self.scan == "value" and not self.sources and (self.owner.pending or self.owner.key):
            raise ValueError(f"{self.id}: scan 'value' needs owner.key or values, or a present code owner")
        return self

    @property
    def sources(self) -> tuple[Source, ...]:
        if self.values or not self.owner.key or self.owner.pending or self.owner.repo == "live-state":
            return self.values
        return (Source(path=self.owner.path, key=self.owner.key, versioned=self.owner.versioned),)


class Plane(BaseModel):
    model_config = _FROZEN
    owners: tuple[str, ...] = Field(min_length=1)  # owner path globs this plane may use


class Lifecycle(BaseModel):
    """One registry's lifecycle (T2.6): how its rows, records or files are created, updated, deleted and pruned, and
    how old one may get. live_state.py versions reports each ``files`` match past ``max_age`` as EXPIRED."""

    model_config = _FROZEN
    id: str = Field(pattern=r"^[a-z0-9-]+$")
    plane: Literal["Control", "Execution", "Build", "Shared"]
    what: str = Field(min_length=1)
    create: str = Field(min_length=1)
    update: str = Field(min_length=1)
    delete: str = Field(min_length=1)
    # Free text, or "evidence-retention:<kind>": that retention rule owns the period.
    prune: str = Field(min_length=1)
    max_age: str = Field(pattern=r"^(never|[1-9][0-9]*[hd])$")
    files: str | None = None  # a tracked path glob whose last commit is the age
    versioned: bool = False  # the highest version of ``files`` is the active one and never expires
    refresh: str | None = None

    @model_validator(mode="after")
    def _aged(self) -> Lifecycle:
        if self.files and self.max_age != "never" and not self.refresh:
            raise ValueError(f"{self.id}: files with a max_age need the refresh command")
        return self


class Registry(BaseModel):
    model_config = _FROZEN
    version: Literal["1"]
    planes: dict[str, Plane]
    categories: dict[str, str]  # value category -> the one plane that owns it
    entries: tuple[Entry, ...]
    registries: tuple[Lifecycle, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _rules(self) -> Registry:
        ids = [entry.id for entry in self.entries]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate value ids")
        names = [item.id for item in self.registries]
        if len(names) != len(set(names)):
            raise ValueError("duplicate registry ids")
        if unknown := set(self.categories.values()) - self.planes.keys():
            raise ValueError(f"categories name unknown planes {sorted(unknown)}")
        for entry in self.entries:
            if entry.category not in self.categories:
                raise ValueError(f"{entry.id}: unknown category {entry.category!r}")
            if entry.plane != self.categories[entry.category]:
                raise ValueError(f"{entry.id}: a {entry.category} value is owned by {self.categories[entry.category]}, "
                                 f"not {entry.plane}")
            if not any(fnmatch.fnmatchcase(entry.owner.path, g) for g in self.planes[entry.plane].owners):
                raise ValueError(f"{entry.id}: owner {entry.owner.path} is not a {entry.plane} location")
        return self


def load_registry(path: Path = REGISTRY) -> Registry:
    return Registry.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def _tool(name: str):
    spec = importlib.util.spec_from_file_location(f"aigp_console_{name}", Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # pydantic resolves annotations through sys.modules
    spec.loader.exec_module(module)
    return module


def roots(root: Path = ROOT, environment: Path = ENVIRONMENT, snapshot: Path | None = None) -> dict[str, Path]:
    """This repository and each use-case kit checkout (np.toml [[use_cases]]) that is checked out. A checkout must be
    at its record's kit pin (the register snapshot, live_state.snapshot_kit_commit; T8.5c): the baseline pins that
    kit's copies, and another commit's would read as new or fixed ones (fail closed)."""
    use_cases, live_state, environments = _tool("use_cases"), _tool("live_state"), _tool("environments")
    found = {".": root}
    for item in use_cases.records(environments.load(environment.stem, environment)):
        path = root / item.checkout()
        if not (path / ".git").exists():
            continue
        try:
            pin = live_state.snapshot_kit_commit(item.id, **({"snapshot": snapshot} if snapshot else {}))
        except live_state.Missing as error:
            raise RegistryError(str(error)) from error
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=path, capture_output=True, text=True,
                              check=False).stdout.strip()
        if head != pin:
            raise RegistryError(f"{path} is at {head or 'no commit'}, the {item.id} record pins kit commit {pin}: "
                                f"check out the pin (git -C {path} checkout {pin})")
        found[item.kit.label] = path
    return found


class _AnyTagLoader(yaml.SafeLoader):
    """CloudFormation short forms (!Ref, !Sub) load as plain values; only owner data is read."""


_AnyTagLoader.add_multi_constructor("!", lambda loader, _tag, node: (
    loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode)
    else loader.construct_sequence(node) if isinstance(node, yaml.SequenceNode) else loader.construct_mapping(node)))


def _document(path: Path, key: str) -> Any:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".toml":
        environments = _tool("environments")
        if path.resolve().parent == environments.CONFIG and path.stem in environments.known():
            return environments.load(path.stem, path)  # its names derived, as every tool reads it
        return tomllib.loads(text)
    if path.suffix == ".json":
        return json.loads(text)
    if path.suffix in (".yaml", ".yml"):
        return yaml.load(text, Loader=_AnyTagLoader)  # noqa: S506 - SafeLoader subclass
    if path.suffix in (".py", ".ts"):
        return {key: _constant(path, text, key)}
    raise RegistryError(f"{path}: no reader for {path.suffix}")


def _constant(path: Path, text: str, name: str) -> Any:
    if path.suffix == ".ts":
        match = re.search(rf"\b{re.escape(name)}\s*=\s*(['\"])(.*?)\1", text)
        if not match:
            raise RegistryError(f"{path}: no string constant {name}")
        return match.group(2)
    constants = {}
    for node in ast.parse(text).body:
        if isinstance(node, ast.Assign | ast.AnnAssign) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    constants.setdefault(target.id, node.value)  # the first assignment, as before
    if name not in constants:
        raise RegistryError(f"{path}: no module-level constant {name}")

    def literal(node: ast.expr, seen: frozenset[str] = frozenset()) -> Any:
        # A tuple or list of other module constants (ENVELOPE_HEADERS) reads each constant's value.
        if isinstance(node, ast.Name) and node.id in constants and node.id not in seen:
            return literal(constants[node.id], seen | {node.id})
        if isinstance(node, ast.Tuple | ast.List):
            return [literal(item, seen) for item in node.elts]
        try:
            return ast.literal_eval(node)
        except ValueError as error:
            raise RegistryError(f"{path}: {name} is not a literal: {error}") from error
    return literal(constants[name])


def _segments(key: str) -> list[str]:
    return [part.strip('"') for part in re.findall(r'"[^"]*"|\*\[[^\]]*\]|[^.]+', key)]


def _walk(node: Any, segments: list[str], key: str) -> Iterator[tuple[str, Any]]:
    if not segments:
        if isinstance(node, list):
            for item in node:
                yield from _walk(item, [], key)
        elif isinstance(node, str | int | float | bool):
            yield key, node
        else:
            raise RegistryError(f"key {key!r} holds a {type(node).__name__}, not a value")
        return
    head, rest = segments[0], segments[1:]
    if head == "@keys" and isinstance(node, dict) and not rest:
        yield from ((str(name), str(name)) for name in node)
    elif head.startswith("*"):
        field, _, wanted = head[2:-1].partition("=") if head != "*" else ("", "", "")
        items = node.items() if isinstance(node, dict) else ((key, item) for item in node)
        for name, item in items:
            if not field or (isinstance(item, dict) and str(item.get(field)) == wanted):
                yield from _walk(item, rest, str(name))
    elif isinstance(node, dict) and head in node:
        yield from _walk(node[head], rest, head)
    else:
        raise RegistryError(f"no key {head!r}")


def _version(path: Path) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", path.name))


def _owner_files(location: Location, found: dict[str, Path]) -> list[Path]:
    base = found[location.repo]
    if not any(c in location.relative for c in "*?["):
        return [base / location.relative]
    files = sorted(base.glob(location.relative), key=_version)
    # A versioned set (the hub catalog: each version an immutable, signed record) is one owner; the highest
    # version is the active one, and earlier versions are its history, not copies.
    return files[-1:] if location.versioned else files


def source_values(entry: Entry, source: Source, found: dict[str, Path]) -> list[tuple[str, str]]:
    """(key, value) pairs a source holds, in order, after ``extract``; RegistryError when it is missing."""
    files = _owner_files(source, found)
    if not files or not all(path.is_file() for path in files):
        raise RegistryError(f"{entry.id}: {source.path} is missing")
    values: list[tuple[str, str]] = []
    for path in files:
        try:
            pairs = list(_walk(_document(path, source.key), _segments(source.key), ""))
        except RegistryError as error:
            raise RegistryError(f"{entry.id}: {path.name} {source.key}: {error}") from error
        for key, raw in pairs:
            text = str(raw).lower() if isinstance(raw, bool) else str(raw)
            if source.extract:
                match = re.fullmatch(source.extract, text)
                if not match:
                    raise RegistryError(f"{entry.id}: {text!r} does not match extract {source.extract!r}")
                text = match.group(1)
            if len(text) >= source.min_length and (key, text) not in values:
                values.append((key, text))
    if not values:
        raise RegistryError(f"{entry.id}: {source.path} {source.key} holds no value")
    return values


def check_owner(entry: Entry, found: dict[str, Path]) -> None:
    """A present owner exists (and holds its key); a live-state owner names a register field. Fail closed."""
    owner = entry.owner
    if owner.repo == "live-state":
        fields = json.loads(LIVE_SCHEMA.read_text(encoding="utf-8"))["properties"]
        if not owner.pending and _segments(owner.relative)[0] not in fields:
            raise RegistryError(f"{entry.id}: the live-state register has no field {owner.relative}")
        return
    if owner.pending or owner.repo not in found:
        return
    if owner.key:
        source_values(entry, Source(path=owner.path, key=owner.key, versioned=owner.versioned), found)
    elif not _owner_files(owner, found) or not all(path.exists() for path in _owner_files(owner, found)):
        raise RegistryError(f"{entry.id}: owner {owner.path} is missing")


def _patterns(source: Source, values: list[tuple[str, str]]) -> list[tuple[str, re.Pattern[str]]]:
    """(literal, regex) pairs: a regex only runs on a file that holds its literal."""
    templates = source.contexts or (r"(?<![\w.:/-]){value}(?![\w-])",)
    sequence = r"[^\w\n]{1,4}(?:\w+[^\w\n]{1,4})?".join(re.escape(v) for _, v in values)
    built: set[tuple[str, str]] = set()
    for template in templates:
        if "{sequence}" in template:
            built.add((values[0][1], template.replace("{sequence}", sequence)))
        else:
            built |= {(v, template.replace("{value}", re.escape(v)).replace("{key}", re.escape(k))) for k, v in values}
    return [(literal, re.compile(item, re.MULTILINE)) for literal, item in sorted(built)]


def git_files(repo: Path) -> list[str]:
    output = subprocess.check_output(("git", "ls-files", "-z"), cwd=repo)
    return [item.decode() for item in output.split(b"\0") if item]


def _scannable(path: str) -> bool:
    return not path.endswith(SKIP_SUFFIXES) and not any(fnmatch.fnmatchcase(path, p) for p in SKIP_PATHS)


def _label(repo: str, path: str) -> str:
    return path if repo == "." else f"{repo}:{path}"


def _matches(label: str, globs: list[str] | tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(label, glob) for glob in globs)


def scan(registry: Registry, found: dict[str, Path],
         list_files: Callable[[Path], list[str]] = git_files) -> set[str]:
    """``<value id>:<path>`` per file that holds an owned value outside its owner and its allowed places.

    A present owner that repeats one of its own values under another key is a finding on the owner file too.
    Values whose source sits in a checkout that is not here (the sibling) are not compared.
    """
    own = {str(REGISTRY.relative_to(ROOT)), str(BASELINE.relative_to(ROOT))}
    texts: dict[str, str] = {}
    for repo, base in found.items():
        for path in list_files(base):
            label = _label(repo, path)
            if _scannable(path) and label not in own and (base / path).is_file():
                try:
                    texts[label] = (base / path).read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    continue
    findings: set[str] = set()
    for entry in registry.entries:
        check_owner(entry, found)
        owner = [] if entry.owner.pending else [entry.owner.path]
        candidates = [label for label in texts
                      if not _matches(label, [*owner, *(d.path for d in entry.allowed)])
                      and (not entry.scope or _matches(label, entry.scope))]
        if entry.scan == "shape":
            shape = re.compile(entry.pattern)
            findings |= {f"{entry.id}:{label}" for label in candidates if shape.search(texts[label])}
            continue
        if entry.scan == "file":
            if entry.owner.repo in found:
                name = Path(entry.owner.relative).name
                findings |= {f"{entry.id}:{label}" for label in candidates if Path(label).name == name}
            continue
        for source in entry.sources:
            if source.repo not in found:
                continue
            patterns = _patterns(source, source_values(entry, source, found))
            findings |= {f"{entry.id}:{label}" for label in candidates
                         if any(literal in texts[label] and p.search(texts[label]) for literal, p in patterns)}
            # One scalar key holds the value once; the same value under a second key is a second owner in one file.
            repeats = source.path == entry.owner.path and source.path in texts and not any(
                "{sequence}" in t for t in source.contexts) and not re.search(r"\*|@keys", source.key)
            if owner and repeats and any(len(p.findall(texts[source.path])) > 1 for _, p in patterns):
                findings.add(f"{entry.id}:{source.path}")
    return findings


def load_baseline(path: Path = BASELINE) -> set[str]:
    body = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {f"{item['id']}:{match}" for item in body["values"] for match in item["copies"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["scan"])
    parser.parse_args(argv)
    for finding in sorted(scan(load_registry(), roots())):
        print(finding)
    return 0


if __name__ == "__main__":
    sys.exit(main())
