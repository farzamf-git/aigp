"""Command-line interface for application-neutral testing utilities."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from agentic_harness_testing.contracts import (
    CertificationPlan,
    ExecutionContext,
    PlanRequest,
    ProbeResult,
    ProbeStatus,
    RunSummary,
    SideEffectClass,
)
from agentic_harness_testing.evidence import (
    LocalEvidenceStore,
    LocalProbeResultStore,
    render_junit_report,
    render_probe_results,
)
from agentic_harness_testing.execution import (
    CallableProbeExecutor,
    CommandProbeExecutor,
    ExecutionPolicy,
    LocalProbeExecutor,
    LocalSubprocessRunner,
    MutationGuard,
)
from agentic_harness_testing.integrations import (
    build_harness_local_callables,
    build_harness_local_commands,
    build_harness_planner,
    load_harness_catalog,
)
from agentic_harness_testing.lifecycle import FileResumeStore, LifecycleOrchestrator
from agentic_harness_testing.schema import stale_schemas, write_schemas
from agentic_harness_testing.source import resolve_source_identity


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentic-testing")
    subparsers = parser.add_subparsers(dest="command", required=True)
    schemas = subparsers.add_parser("schemas", help="render or validate JSON schemas")
    schemas.add_argument("--output", type=Path, required=True)
    schemas.add_argument("--check", action="store_true")
    plan = subparsers.add_parser("plan", help="render a deterministic AIGP plan")
    plan.add_argument("--repository-root", type=Path, default=Path.cwd())
    plan.add_argument("--profile", default="local")
    plan.add_argument("--request-id", default="cli-plan")
    plan.add_argument("--capability", action="append", default=[])
    plan.add_argument("--probe", action="append", default=[])
    plan.add_argument("--region")
    plan.add_argument("--apply", action="store_true")
    plan.add_argument("--strict", action="store_true")
    plan.add_argument("--format", choices=("text", "json"), default="text")
    plan.add_argument("--output", type=Path)
    run = subparsers.add_parser("run", help="execute a resumable local AIGP plan")
    run.add_argument("--repository-root", type=Path, default=Path.cwd())
    run.add_argument("--profile", default="local")
    run.add_argument("--request-id", default="cli-run")
    run.add_argument("--capability", action="append", default=[])
    run.add_argument("--probe", action="append", default=[])
    run.add_argument("--strict", action="store_true")
    run.add_argument("--run-id")
    run.add_argument(
        "--artifact-root",
        type=Path,
        default=Path("build/certification/harness"),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run one utility command."""

    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "schemas":
        if args.check:
            stale = stale_schemas(args.output)
            if stale:
                print("stale schemas: " + ", ".join(stale))
                return 1
            print("schemas are current")
            return 0
        paths = write_schemas(args.output)
        for path in paths:
            print(path)
        return 0
    if args.command == "plan":
        planner = build_harness_planner(args.repository_root)
        plan = planner.plan(
            PlanRequest(
                request_id=args.request_id,
                profile=args.profile,
                selected_probe_ids=tuple(args.probe),
                apply=args.apply,
                strict=args.strict,
                region=args.region,
            ),
            capabilities=tuple(args.capability),
        )
        rendered = _render_plan(plan, format_name=args.format)
        if args.output is None:
            print(rendered)
        else:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(rendered + "\n", encoding="utf-8")
        return 0
    if args.command == "run":
        if args.profile not in {"local", "deployment-contract"}:
            parser.error(
                "the executable runner supports only local and deployment-contract profiles"
            )
        root = args.repository_root.resolve()
        planner = build_harness_planner(root)
        plan = planner.plan(
            PlanRequest(
                request_id=args.request_id,
                profile=args.profile,
                selected_probe_ids=tuple(args.probe),
                strict=args.strict,
            ),
            capabilities=tuple(args.capability),
        )
        unsafe = tuple(
            probe.probe_id
            for probe in plan.probes
            if probe.side_effect not in {SideEffectClass.NONE, SideEffectClass.READ_ONLY}
        )
        if unsafe:
            parser.error(
                "local execution cannot run probes with external side effects: " + ", ".join(unsafe)
            )
        run_id = args.run_id or f"harness-local-{plan.digest[:16]}"
        run_root = (root / args.artifact_root / run_id).resolve()
        guard = MutationGuard(
            ExecutionPolicy(
                allowed_commands=frozenset({"uv"}),
                max_subprocess_seconds=600,
            )
        )
        subprocess_runner = LocalSubprocessRunner(guard)
        catalog = load_harness_catalog(root)
        commands = build_harness_local_commands(root, catalog)
        callables = build_harness_local_callables(
            commands,
            subprocess_runner,
            LocalEvidenceStore(run_root / "command-evidence"),
        )
        executor = LocalProbeExecutor(
            command=CommandProbeExecutor(commands, subprocess_runner, guard),
            callable_=CallableProbeExecutor(callables, guard),
        )
        outcome = LifecycleOrchestrator(
            executor=executor,
            resume_store=FileResumeStore(run_root / "resume"),
            evidence_store=LocalProbeResultStore(run_root / "probe-results"),
        ).run(
            plan,
            ExecutionContext(
                run_id=run_id,
                plan_digest=plan.digest,
                strict=args.strict,
                artifact_root=str(run_root),
            ),
        )
        source = resolve_source_identity(root)
        _write_run_artifacts(
            run_root,
            plan,
            outcome.summary,
            outcome.results,
            source_revision=source.revision,
            worktree_clean=source.worktree_clean,
        )
        print(
            f"run_id={run_id}\n"
            f"status={outcome.summary.status.value}\n"
            f"passed={outcome.summary.passed}\n"
            f"failed={outcome.summary.failed}\n"
            f"skipped={outcome.summary.skipped}\n"
            f"artifact_root={run_root}"
        )
        return 0 if outcome.summary.status is ProbeStatus.PASS else 1
    raise AssertionError(f"unhandled command: {args.command}")


def _render_plan(plan: CertificationPlan, *, format_name: str) -> str:
    if format_name == "json":
        return json.dumps(
            plan.model_dump(mode="json"),
            indent=2,
            sort_keys=True,
        )
    lines = [
        f"plan_id={plan.plan_id}",
        f"plan_digest={plan.digest}",
        f"source_fingerprint={plan.source_fingerprint}",
        f"profile={plan.request.profile}",
        f"probe_count={len(plan.probes)}",
    ]
    lines.extend(
        f"{index:03d} {probe.phase:<14} {probe.side_effect.value:<12} {probe.probe_id}"
        for index, probe in enumerate(plan.probes, start=1)
    )
    return "\n".join(lines)


def _write_run_artifacts(
    root: Path,
    plan: CertificationPlan,
    summary: RunSummary,
    results: tuple[ProbeResult, ...],
    *,
    source_revision: str,
    worktree_clean: bool,
) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "plan.json").write_text(
        json.dumps(plan.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (root / "summary.json").write_text(
        json.dumps(summary.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (root / "source.json").write_text(
        json.dumps(
            {
                "schema_version": "1",
                "source_revision": source_revision,
                "worktree_clean": worktree_clean,
                "plan_digest": plan.digest,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    (root / "summary.md").write_text(render_probe_results(results), encoding="utf-8")
    (root / "results.xml").write_text(
        render_junit_report(summary, results) + "\n",
        encoding="utf-8",
    )
    (root / "completed-at.txt").write_text(
        datetime.now(UTC).isoformat() + "\n",
        encoding="utf-8",
    )
