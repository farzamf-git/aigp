"""aigp: one front door to the existing onboarding tools. It wraps them and adds no check of its own.

    aigp.py doctor  --environment np --use-case <id>   host doctor, DR21 preflight, live_state versions (drift)
    aigp.py plan    --environment np --use-case <id>   host plan-deploy and the DR21 preflight (read-only)
    aigp.py explain <code>                             cause, owner and fix of a refusal code
    aigp.py status  --environment np [--use-case <id>] the live-state register's view and per-round repeats (no AWS call)
    aigp.py up|promote ...                             aigp_up.py (its own arguments)
    aigp.py init ...                                   use_case_kit.py init (its own arguments)

``plan`` never runs ``host.py plan``: that operation uploads the Lambda artifacts. ``plan-deploy`` and the
preflight are read-only (no change set, no upload, no signing).
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import importlib.util
import io
import json
import re
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parents[3]
MODES = TOOLS.parent / "iam-catalog/preflight-modes.yaml"
HOOKUP_FLOW = ROOT / "apps/console/api/src/aigp_console_api/onboarding/hookup_flow.py"
ROUTES = tuple(ROOT / "apps/console/api/src/aigp_console_api" / name for name in ("policy_routes.py", "hookup_routes.py"))


def load(name: str):
    """A sibling tool module by file name (host.sibling_tool's loader, so the module names match)."""
    spec = importlib.util.spec_from_file_location(f"aigp_console_{name}", TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def line(ok: bool, name: str, detail: str) -> bool:
    print(f"{'✓' if ok else '✗'} {name}: {detail}")
    return ok


def kit_preflight(kit, session, args) -> bool:
    """use_case_kit.py preflight: its STOP message is the fix line."""
    try:
        findings = kit.preflight(session, argparse.Namespace(environment=args.environment, use_case=args.use_case))
    except (kit.StepRefused, kit.live_state().LiveStateError) as refused:
        return line(False, "use_case_kit preflight", str(refused))
    return line(True, "use_case_kit preflight", f"{len(findings)} findings, none blocking")


def doctor(args, *, tool=load, session_factory=None) -> int:
    host, kit = tool("host"), tool("use_case_kit")
    config = host.environment_config(args.environment)
    session = (session_factory or __import__("boto3").Session)(region_name=config["region"])
    results = []
    # 1. host.py doctor: the live_runner preflight every host.py live operation runs first.
    runner = tool("live_runner")
    try:
        runner.install_guards(session, config)
        checks = host.doctor(runner, config, session, session.client("sts", config=kit.CLIENT_CONFIG).get_caller_identity(), args.environment)
        results += [line(check.ok, check.name, check.detail) for check in checks]
    except Exception as error:  # noqa: BLE001 - the doctor reports a crash as a failed check and runs the next one
        results.append(line(False, "host doctor", f"{type(error).__name__}: {error}"))
    # 2. DR21 onboarding preflight.
    results.append(kit_preflight(kit, session, args))
    # 3. live_state.py versions: drift fails; unknown (a fact the register cannot answer) is a WARN, never silent.
    state = tool("live_state")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = state.main(["versions", "--environment", args.environment], session_factory=session_factory)
    report = json.loads(out.getvalue()) if code == 0 else {"drift": ["versions failed"], "rows": []}
    drift = report["drift"]
    unknown = [row["name"] for row in report.get("rows", ()) if row.get("drift") == "unknown"]
    results.append(line(not drift, "live_state versions",
                        f"drift: {', '.join(drift)}; run live_state.py versions --text" if drift else "no drift"))
    if unknown:
        print(f"- WARN live_state versions: {len(unknown)} unknown: {', '.join(unknown)}")
    return 0 if all(results) else 1


def plan(args, *, tool=load, session_factory=None) -> int:
    host = tool("host")
    config = host.environment_config(args.environment)
    argv = ["plan-deploy", "--environment", args.environment, "--account", config["account"],
            "--region", config["region"], "--stack", config["stacks"]["console"]]
    try:
        host.main(argv + (["--inputs", str(args.inputs)] if args.inputs else []))
        ok = line(True, "host plan-deploy", "the steps above would run")
    except SystemExit as stop:
        ok = line(not stop.code, "host plan-deploy", f"exit {stop.code}")
    except Exception as error:  # noqa: BLE001 - reported, the preflight still runs
        ok = line(False, "host plan-deploy", f"{type(error).__name__}: {error}")
    session = (session_factory or __import__("boto3").Session)(region_name=config["region"])
    return 0 if kit_preflight(tool("use_case_kit"), session, args) and ok else 1


def _comment_blocks(text: str):
    """(family, mode, comment block above it) for each preflight-modes.yaml family."""
    comments: list[str] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped.startswith("#"):
            comments.append(stripped.lstrip("# "))
        elif match := re.match(r"\s{2}([a-z_]+):\s*\{mode:\s*(\w+)", raw):
            yield match.group(1), match.group(2), " ".join(comments)
            comments = []
        else:
            comments = []


def refusal_codes(tool=load) -> dict[str, list[dict]]:
    """One table read from the sources that own the codes; nothing is copied here."""
    table: dict[str, list[dict]] = {}

    def add(code, cause, owner, fix):
        table.setdefault(code, []).append({"cause": cause, "owner": owner, "fix": fix})

    for family, mode, note in _comment_blocks(MODES.read_text()):
        owner = f"preflight-modes.yaml family {family} (mode {mode})"
        add(family, note or f"a {family} preflight finding", owner, "fix the finding it names, then rerun aigp doctor")
        if "Refusal codes include" in note:
            for code in re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", note.split("Refusal codes include", 1)[1]):
                add(code, note, owner, "fix the kit or record it names, then rerun aigp doctor")
    for check, kind in tool("use_case_kit").READ_KINDS.items():
        add(kind, f"the DR21 '{check}' check could not read or parse its data",
            f"use_case_kit.py onboarding_preflight check {check}", f"fix the {check} data, then rerun aigp doctor")
    # The hook-up preflight's registry gate (hookup_flow.REGISTRY_REFUSALS), read without importing the module.
    flow = {node.targets[0].id: ast.literal_eval(node.value) for node in ast.parse(HOOKUP_FLOW.read_text()).body
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) in {"REGISTRY_RULE",
                                                                                        "REGISTRY_REFUSALS"}}
    for code, cause in flow["REGISTRY_REFUSALS"].items():
        add(code, cause, f"hookup_flow.py rule {flow['REGISTRY_RULE']}",
            "approve the record in the stage's Agent Registry for this exact digest, then start a new attempt")
    for path in ROUTES:
        for node in ast.walk(ast.parse(path.read_text())):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "HTTPException" and node.args
                    and isinstance(node.args[0], ast.Constant) and len(node.args) > 1):
                detail = node.args[1]
                text = detail.value if isinstance(detail, ast.Constant) else ast.unparse(detail)
                add(str(node.args[0].value), text, f"{path.name}:{node.lineno}", text)
    return table


def explain(args, *, tool=load, session_factory=None) -> int:  # noqa: ARG001 - one main signature
    table = refusal_codes(tool)
    if args.code not in table:
        print(f"✗ unknown code {args.code} ({len(table)} known: preflight-modes.yaml, READ_KINDS, route HTTPExceptions)")
        return 1
    for entry in table[args.code]:
        print(f"{args.code}\n  cause: {entry['cause']}\n  owner: {entry['owner']}\n  fix:   {entry['fix']}")
    return 0


def status(args, *, tool=load, session_factory=None) -> int:  # noqa: ARG001 - one main signature
    """Where each use case stands, read from the live-state register only (refresh it first for current facts)."""
    register = tool("live_state").Register.for_environment(args.environment)
    state = register.load()
    terminal = set(tool("np_acceptance").TERMINAL)  # the Step Functions end states, owned there
    wanted = {args.use_case} if args.use_case else None
    print(f"register {args.environment} refreshed {state.refreshed_at or 'never'}")
    for use_case, pin in sorted(state.kit_pins.items()):
        if wanted and use_case not in wanted:
            continue
        print(f"\n{use_case}: kit {pin.commit[:12]} names {pin.control_bundle_ref or 'no hub version'}")
        latest: dict[str, object] = {}
        for attempt in state.hookup_attempts.values():
            if attempt.use_case_ref == pin.use_case_ref and attempt.attempt_seq > getattr(
                    latest.get(attempt.stage), "attempt_seq", 0):
                latest[attempt.stage] = attempt
        for stage, attempt in sorted(latest.items()):
            failure = (attempt.receipt or {}).get("failure") or ""
            pending = "" if attempt.status in terminal else " (pending)"
            print(f"  {stage}: attempt {attempt.attempt_seq} {attempt.status}{pending} {attempt.execution_arn or ''}"
                  f"{' failure: ' + str(failure) if failure else ''}")
    for scope, head in sorted(state.bundle_heads.items()):
        print(f"head {scope}: v{head.version} {head.bundle_digest[:19]}")
    for gateway, engine in sorted(state.policy_engines.items()):
        waiting = sorted(name for name, policy in engine.policies.items() if policy.enforcement_mode == "LOG_ONLY")
        print(f"engine {gateway} {engine.mode}: {len(waiting)} LOG_ONLY policies waiting"
              f"{': ' + ', '.join(waiting) if waiting else ''}")
    return repeats(register.path.parent / tool("live_runner").EXECUTIONS)


SHOWN_ROUNDS = 3  # the latest rounds aigp status prints


def repeats(path: Path) -> int:
    """T5.5: per round (a plan-deploy line starts one), executions by kind and repeats: a second run of one kind, step
    and key in the same round (the target is 0). An unreadable ledger is unknown, never 0 repeats: exit 1."""
    if not path.is_file():
        print("rounds: no executions recorded yet")
        return 0
    rounds: list[dict] = []
    number = 0
    try:
        for number, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            entry = json.loads(text)
            kind, step, key, at = entry["kind"], entry["step"], entry["key"], entry["at"]
            if kind == "round" or not rounds:  # lines before the first plan-deploy form their own round
                rounds.append({"at": at, "commit": key if kind == "round" else "", "counts": {}, "seen": set(),
                               "repeats": [], "deployed": []})
            if kind == "round":
                continue
            current = rounds[-1]
            current["counts"][kind] = current["counts"].get(kind, 0) + 1
            if (kind, step, key) in current["seen"]:
                current["repeats"].append(f"{kind} {step}")
            current["seen"].add((kind, step, key))
            if kind == "deploy":
                current["deployed"].append(step)
    except (OSError, ValueError, KeyError, TypeError) as error:
        line(False, "rounds", f"unknown: {path} line {number} is unreadable ({type(error).__name__}: {error})")
        return 1
    for item in rounds[-SHOWN_ROUNDS:]:
        counts = ", ".join(f"{count} {kind}" for kind, count in item["counts"].items()) or "no executions"
        found, deployed = item["repeats"], item["deployed"]
        print(f"round {item['at']} {item['commit'][:12]}: {counts}; {len(found)} repeats"
              f"{': ' + ', '.join(found) if found else ''}; {len(deployed)} stack deploys"
              f"{': ' + ', '.join(deployed) if deployed else ''}")
    return 0


# Subcommands whose tool owns its own arguments: aigp passes argv through unchanged.
PASS_THROUGH = {"up": "aigp_up", "promote": "aigp_up", "init": "use_case_kit"}


def main(argv=None, **kwargs) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] in PASS_THROUGH:
        return kwargs.get("tool", load)(PASS_THROUGH[argv[0]]).main(argv)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("doctor", "plan"):
        command = commands.add_parser(name)
        command.add_argument("--environment", required=True)
        command.add_argument("--use-case", required=True, help="The [[use_cases]] id the DR21 preflight checks")
        if name == "plan":
            command.add_argument("--inputs", type=Path, help="host.py plan-deploy --inputs")
    commands.add_parser("explain").add_argument("code")
    status_command = commands.add_parser("status")
    status_command.add_argument("--environment", required=True)
    status_command.add_argument("--use-case", help="One [[use_cases]] id (default: every pinned use case)")
    args = parser.parse_args(argv)
    return {"doctor": doctor, "plan": plan, "explain": explain, "status": status}[args.command](args, **kwargs)


if __name__ == "__main__":
    raise SystemExit(main())
