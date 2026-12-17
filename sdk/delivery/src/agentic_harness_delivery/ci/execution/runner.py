"""Shell-free profile execution with credential isolation and safe evidence."""

from __future__ import annotations

import inspect
import json
import os
import re
import subprocess
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path

from agentic_harness_delivery.ci.contracts.evidence import (
    CheckEvidence,
    CheckStatus,
    EvidenceAttribute,
)
from agentic_harness_delivery.ci.execution.credentials import isolated_environment
from agentic_harness_delivery.ci.execution.models import CommandExecution
from agentic_harness_delivery.ci.profiles.models import (
    CIProfile,
    CIProfileResult,
    CommandCheck,
    CredentialMode,
)

LegacyExecutor = Callable[[CommandCheck, Path], CommandExecution]
EnvironmentAwareExecutor = Callable[
    [CommandCheck, Path, Mapping[str, str]],
    CommandExecution,
]
Executor = LegacyExecutor | EnvironmentAwareExecutor
_MAX_DIAGNOSTIC_CHARACTERS = 256_000
_SENSITIVE_ASSIGNMENT = re.compile(
    r"(?i)\b(authorization|api[-_]?key|client[-_]?secret|credential|password|"
    r"private[-_]?key|session[-_]?token|token)(\s*[:=]\s*)([^\s,;]+)"
)
_BEARER_TOKEN = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_EMAIL_ADDRESS = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_AWS_ACCESS_KEY = re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")


def subprocess_executor(
    check: CommandCheck,
    cwd: Path,
    environment: Mapping[str, str],
) -> CommandExecution:
    """Execute one profile command without a shell or ambient environment."""

    completed = subprocess.run(
        list(check.command),
        cwd=cwd,
        env=dict(environment),
        capture_output=True,
        text=True,
        timeout=check.timeout_seconds,
        check=False,
    )
    return CommandExecution(
        returncode=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
    )


def run_profile(
    profile: CIProfile,
    *,
    cwd: Path,
    executor: Executor = subprocess_executor,
    stop_on_failure: bool = True,
    source_environment: Mapping[str, str] | None = None,
    diagnostics_directory: Path | None = None,
) -> CIProfileResult:
    """Execute a profile and emit content-free immutable evidence.

    Raw stdout and stderr remain available only to the in-memory executor result.
    They are never copied into summaries, attributes, or persisted profile
    evidence.
    """

    source = os.environ if source_environment is None else source_environment
    with tempfile.TemporaryDirectory(prefix="agentic-ci-home-") as hermetic_home:
        return _run_checks(
            profile,
            cwd=cwd,
            executor=executor,
            stop_on_failure=stop_on_failure,
            source_environment=source,
            hermetic_home=hermetic_home,
            diagnostics_directory=diagnostics_directory,
        )


def _run_checks(
    profile: CIProfile,
    *,
    cwd: Path,
    executor: Executor,
    stop_on_failure: bool,
    source_environment: Mapping[str, str],
    hermetic_home: str,
    diagnostics_directory: Path | None,
) -> CIProfileResult:
    """Execute every check against its least-privilege child environment."""

    evidence: list[CheckEvidence] = []
    for check in profile.checks:
        mode = check.credential_mode or profile.credential_mode
        environment = isolated_environment(
            profile.environment_policy,
            mode=mode.value,
            source=source_environment,
            hermetic_home=hermetic_home,
        )
        redacted_values = _credential_values(profile, source_environment, mode)
        try:
            result = _invoke_executor(executor, check, cwd, environment)
            diagnostic_ref = _write_diagnostics(
                check,
                result=result,
                directory=diagnostics_directory,
                redacted_values=redacted_values,
            )
            status = CheckStatus.PASSED if result.returncode == 0 else CheckStatus.FAILED
            attributes = [
                EvidenceAttribute(name="control", value=check.control.value),
                EvidenceAttribute(name="returncode", value=str(result.returncode)),
                EvidenceAttribute(
                    name="credential_mode",
                    value=mode.value,
                ),
            ]
            if diagnostic_ref is not None:
                attributes.append(EvidenceAttribute(name="diagnostic_ref", value=diagnostic_ref))
            item = CheckEvidence(
                check_id=check.check_id,
                status=status,
                summary=f"{check.description}: {status.value}",
                attributes=tuple(attributes),
            )
        except (OSError, subprocess.SubprocessError) as error:
            diagnostic_ref = _write_diagnostics(
                check,
                result=CommandExecution(
                    returncode=-1,
                    stderr=f"{type(error).__name__}: {error}",
                ),
                directory=diagnostics_directory,
                redacted_values=redacted_values,
            )
            attributes = [
                EvidenceAttribute(name="control", value=check.control.value),
                EvidenceAttribute(
                    name="credential_mode",
                    value=mode.value,
                ),
            ]
            if diagnostic_ref is not None:
                attributes.append(EvidenceAttribute(name="diagnostic_ref", value=diagnostic_ref))
            item = CheckEvidence(
                check_id=check.check_id,
                status=CheckStatus.ERROR,
                summary=f"{check.description}: {type(error).__name__}",
                attributes=tuple(attributes),
            )
        evidence.append(item)
        if stop_on_failure and check.required and not item.passed:
            break
    required_by_id = {check.check_id: check for check in profile.checks if check.required}
    evidence_by_id = {item.check_id: item for item in evidence}
    passed = all(
        check_id in evidence_by_id and evidence_by_id[check_id].passed
        for check_id in required_by_id
    )
    return CIProfileResult(
        profile_id=profile.profile_id,
        profile_digest=profile.policy_digest(),
        declared_check_ids=tuple(check.check_id for check in profile.checks),
        required_check_ids=frozenset(check.check_id for check in profile.checks if check.required),
        required_controls=profile.required_controls,
        passed=passed,
        checks=tuple(evidence),
    )


def _invoke_executor(
    executor: Executor,
    check: CommandCheck,
    cwd: Path,
    environment: Mapping[str, str],
) -> CommandExecution:
    """Invoke legacy or environment-aware executors without masking their errors."""

    signature = inspect.signature(executor)
    try:
        signature.bind(check, cwd, environment)
    except TypeError as three_argument_error:
        try:
            signature.bind(check, cwd)
        except TypeError:
            raise three_argument_error
        return executor(check, cwd)
    return executor(check, cwd, environment)


def _credential_values(
    profile: CIProfile,
    source_environment: Mapping[str, str],
    mode: CredentialMode,
) -> tuple[str, ...]:
    """Return explicit credential values that must be removed from diagnostics."""

    credential_names = profile.environment_policy.credential_names(mode.value)
    values = {
        source_environment[name]
        for name in credential_names
        if name in source_environment and len(source_environment[name]) >= 4
    }
    return tuple(sorted(values, key=len, reverse=True))


def _redact_diagnostic(text: str, redacted_values: tuple[str, ...]) -> str:
    """Produce bounded human diagnostics without credential or common PII forms."""

    redacted = text
    for value in redacted_values:
        redacted = redacted.replace(value, "[REDACTED]")
    redacted = _SENSITIVE_ASSIGNMENT.sub(r"\1\2[REDACTED]", redacted)
    redacted = _BEARER_TOKEN.sub("Bearer [REDACTED]", redacted)
    redacted = _EMAIL_ADDRESS.sub("[REDACTED_EMAIL]", redacted)
    redacted = _AWS_ACCESS_KEY.sub("[REDACTED_AWS_ACCESS_KEY]", redacted)
    if len(redacted) > _MAX_DIAGNOSTIC_CHARACTERS:
        redacted = redacted[:_MAX_DIAGNOSTIC_CHARACTERS] + "\n[TRUNCATED BY AGENTIC CI]\n"
    return redacted


def _write_diagnostics(
    check: CommandCheck,
    *,
    result: CommandExecution,
    directory: Path | None,
    redacted_values: tuple[str, ...],
) -> str | None:
    """Write a separate redacted log while keeping profile evidence content-free."""

    if directory is None:
        return None
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{check.check_id}.log"
    payload = (
        f"check_id={check.check_id}\n"
        f"returncode={result.returncode}\n"
        "\n[stdout]\n"
        f"{result.stdout}\n"
        "\n[stderr]\n"
        f"{result.stderr}\n"
    )
    path.write_text(_redact_diagnostic(payload, redacted_values), encoding="utf-8")
    path.chmod(0o600)
    return path.name


def write_profile_result(result: CIProfileResult, path: Path) -> None:
    """Persist deterministic, content-free profile evidence."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")


def profile_result_from_json(
    path: Path,
    *,
    expected_profile: CIProfile | None = None,
) -> CIProfileResult:
    """Restore profile evidence from its deterministic JSON representation."""

    result = CIProfileResult.model_validate(json.loads(path.read_text(encoding="utf-8")))
    if expected_profile is not None:
        result.require_profile(expected_profile)
    return result


__all__ = [
    "Executor",
    "profile_result_from_json",
    "run_profile",
    "subprocess_executor",
    "write_profile_result",
]
