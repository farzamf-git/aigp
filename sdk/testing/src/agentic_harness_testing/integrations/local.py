"""Local-first resolution of AIGP certification adapters.

Capability manifests own probe identifiers and adapter references.  This module
binds those references to shell-free focused-test commands without introducing
runtime dependencies from capability packages back into ``agentic-testing``.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from types import ModuleType

from agentic_harness_testing.contracts import (
    CapabilityCatalog,
    ExecutionContext,
    FailureClass,
    FailureClassification,
    ProbeDefinition,
    ProbeResult,
    ProbeStatus,
    utc_now,
)
from agentic_harness_testing.evidence import LocalEvidenceStore
from agentic_harness_testing.execution import CommandOutcome, CommandSpec, LocalSubprocessRunner

Clock = Callable[[], datetime]

_CAPABILITY_TEST_PATHS: Mapping[str, tuple[str, ...]] = {
    "aws": ("tests/unit/agentic_aws",),
    "config": ("tests/unit/agentic_config",),
    "contracts": ("tests/unit/agentic_contracts",),
    "identity": ("tests/unit/agentic_identity",),
    "observability": ("tests/unit/agentic_observability",),
    "prompts": (
        "tests/unit/test_persistent_prompt_store.py",
        "tests/unit/test_prompt_harness_structure.py",
        "tests/unit/test_prompt_identity_observability_lifecycle.py",
        "tests/unit/test_prompt_quality.py",
        "tests/unit/test_prompt_registry.py",
    ),
    "gateway": ("tests/unit/agentic_gateway",),
    "registry": ("tests/unit/agentic_registry",),
    "routing": ("tests/unit/agentic_routing",),
    "evaluation": (
        "tests/unit/agentic_evaluation",
        "tests/evaluation/test_harness_certification.py",
        "tests/evaluation/test_sdk_contracts.py",
    ),
    "finops": ("tests/unit/agentic_finops",),
    "guardrails": ("tests/unit/agentic_guardrails",),
    "health": ("tests/unit/agentic_health",),
    "hitl": ("tests/unit/agentic_hitl",),
    "policies": ("tests/unit/agentic_policies",),
    "ci": ("tests/unit/agentic_ci",),
    "cd": ("tests/unit/agentic_cd",),
    "deployment": ("tests/unit/agentic_deployment",),
    "iam": ("tests/unit/agentic_iam",),
}


def build_harness_local_commands(
    repository_root: Path,
    catalog: CapabilityCatalog,
) -> dict[str, CommandSpec]:
    """Resolve every local AIGP adapter reference to a registered command."""

    root = repository_root.resolve()
    commands: dict[str, CommandSpec] = {}
    for manifest in catalog.manifests:
        for probe in manifest.probes:
            command = _command_for_reference(
                root,
                capability=manifest.capability,
                runner_ref=probe.runner_ref,
            )
            existing = commands.get(probe.runner_ref)
            if existing is not None and existing != command:
                raise ValueError(f"adapter reference resolves inconsistently: {probe.runner_ref}")
            commands[probe.runner_ref] = command
    return commands


def build_harness_local_callables(
    commands: Mapping[str, CommandSpec],
    runner: LocalSubprocessRunner,
    evidence_store: LocalEvidenceStore,
    *,
    clock: Clock = utc_now,
) -> dict[str, Callable[[ProbeDefinition, ExecutionContext], ProbeResult]]:
    """Create adapter callables with one subprocess execution per exact command."""

    outcomes: dict[tuple[object, ...], CommandOutcome] = {}

    def callback_for(
        runner_ref: str,
        command: CommandSpec,
    ) -> Callable[[ProbeDefinition, ExecutionContext], ProbeResult]:
        def execute(probe: ProbeDefinition, context: ExecutionContext) -> ProbeResult:
            started_at = clock()
            command_key = _command_key(command)
            outcome = outcomes.get(command_key)
            reused = outcome is not None
            if outcome is None:
                outcome = runner.run(command)
                outcomes[command_key] = outcome
            evidence = evidence_store.store(
                kind="command-output",
                chunks=(
                    f"runner_ref={runner_ref}\n",
                    f"argv={command.argv!r}\n",
                    f"return_code={outcome.return_code}\n",
                    "stdout:\n",
                    outcome.stdout,
                    "\nstderr:\n",
                    outcome.stderr,
                ),
            )
            ended_at = clock()
            if outcome.succeeded:
                suffix = " (reused capability result)" if reused else ""
                return ProbeResult(
                    probe_id=probe.probe_id,
                    status=ProbeStatus.PASS,
                    summary=f"focused local certification passed{suffix}",
                    started_at=started_at,
                    ended_at=ended_at,
                    source_fingerprint=context.plan_digest,
                    evidence=(evidence,),
                )
            summary = f"focused local certification exited with status {outcome.return_code}"
            digest = hashlib.sha256(f"application:{probe.probe_id}:{summary}".encode()).hexdigest()
            return ProbeResult(
                probe_id=probe.probe_id,
                status=ProbeStatus.FAIL,
                summary=summary,
                started_at=started_at,
                ended_at=ended_at,
                source_fingerprint=context.plan_digest,
                evidence=(evidence,),
                failure=FailureClassification(
                    failure_class=FailureClass.APPLICATION,
                    owner=probe.owner,
                    fingerprint=digest,
                    summary=summary,
                ),
            )

        return execute

    return {
        runner_ref: callback_for(runner_ref, command) for runner_ref, command in commands.items()
    }


def _command_for_reference(
    root: Path,
    *,
    capability: str,
    runner_ref: str,
) -> CommandSpec:
    if ":" in runner_ref:
        argv = _load_command_adapter(root, runner_ref)
    else:
        try:
            test_paths = _CAPABILITY_TEST_PATHS[capability]
        except KeyError as error:
            raise ValueError(
                f"capability {capability!r} must provide an importable command adapter"
            ) from error
        missing = tuple(path for path in test_paths if not (root / path).exists())
        if missing:
            raise FileNotFoundError(
                f"focused tests for {capability!r} do not exist: {', '.join(missing)}"
            )
        argv = (
            "uv",
            "run",
            "--extra",
            "dev",
            "--no-sync",
            "pytest",
            "-q",
            *test_paths,
        )
    return CommandSpec(
        argv=argv,
        cwd=root,
        timeout_seconds=600,
        inherit_environment=True,
    )


def _load_command_adapter(root: Path, reference: str) -> tuple[str, ...]:
    module_name, separator, attribute_name = reference.partition(":")
    if not separator or not module_name or not attribute_name:
        raise ValueError(f"invalid command adapter reference: {reference}")
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        if error.name != module_name.split(".", maxsplit=1)[0]:
            raise
        module = _load_source_adapter_module(root, module_name)
    adapter = getattr(module, attribute_name)
    argv = tuple(adapter())
    if not argv or not all(isinstance(value, str) and value for value in argv):
        raise ValueError(f"command adapter returned invalid argv: {reference}")
    return argv


def _load_source_adapter_module(root: Path, module_name: str) -> ModuleType:
    """Load a repository-owned adapter without requiring ``root`` on ``sys.path``."""

    if not module_name.startswith("blueprints."):
        raise ModuleNotFoundError(
            f"command adapter module is not importable: {module_name}",
            name=module_name,
        )
    source_path = (root / Path(*module_name.split("."))).with_suffix(".py").resolve()
    try:
        source_path.relative_to(root)
    except ValueError as error:
        raise ValueError(f"command adapter escapes repository root: {module_name}") from error
    if not source_path.is_file():
        raise ModuleNotFoundError(
            f"command adapter source does not exist: {source_path}",
            name=module_name,
        )
    synthetic_name = (
        "_agentic_harness_certification_"
        + hashlib.sha256(str(source_path).encode()).hexdigest()[:16]
    )
    spec = importlib.util.spec_from_file_location(synthetic_name, source_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load command adapter source: {source_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _command_key(command: CommandSpec) -> tuple[object, ...]:
    return (
        command.argv,
        str(command.cwd) if command.cwd is not None else None,
        tuple(sorted(command.environment.items())),
        command.timeout_seconds,
        command.inherit_environment,
    )
