"""aigp.py: each subcommand dispatches to the existing tools (fakes, no AWS)."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "infra/tools"
spec = importlib.util.spec_from_file_location("aigp_cli_test", TOOLS / "aigp.py")
aigp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(aigp)

CONFIG = {"account": "fake-account", "region": "fake-region", "stacks": {"console": "aigp-console"}}


class Refused(RuntimeError):
    pass


class Session:
    def __init__(self, **_):
        pass

    def client(self, _, **__):
        return SimpleNamespace(get_caller_identity=lambda: {"Account": "fake-account"})


def fakes(calls, *, refuse=False, drift=(), unknown=()):
    check = SimpleNamespace

    def preflight(_session, args):
        calls.append(("preflight", args.use_case))
        if refuse:
            raise Refused("use-case onboarding preflight: use_case_onboarding")
        return []

    def versions_main(argv, **_):
        calls.append(tuple(argv))
        print(json.dumps({"drift": list(drift), "rows": [{"name": name, "drift": "unknown"} for name in unknown]}))
        return 0

    def host_main(argv):
        calls.append(tuple(argv))

    modules = {
        "host": SimpleNamespace(environment_config=lambda _: CONFIG, main=host_main,
                                doctor=lambda *_: [check(name="python", ok=True, detail="3.13"),
                                                   check(name="credentials", ok=False, detail="run aws sso login")]),
        "live_runner": SimpleNamespace(install_guards=lambda *_: None),
        "use_case_kit": SimpleNamespace(preflight=preflight, CLIENT_CONFIG=None, StepRefused=Refused,
                                        live_state=lambda: SimpleNamespace(LiveStateError=LookupError)),
        "live_state": SimpleNamespace(main=versions_main),
    }
    return modules.__getitem__


def test_doctor_prints_one_line_per_check_and_fails_on_any(capsys):
    calls = []
    code = aigp.main(["doctor", "--environment", "np", "--use-case", "uc1"],
                     tool=fakes(calls, drift=["appconfig:gateway-head"]), session_factory=Session)
    out = capsys.readouterr().out.splitlines()
    assert code == 1
    assert out == ["✓ python: 3.13", "✗ credentials: run aws sso login", "✓ use_case_kit preflight: 0 findings, none blocking",
                   "✗ live_state versions: drift: appconfig:gateway-head; run live_state.py versions --text"]
    assert calls == [("preflight", "uc1"), ("versions", "--environment", "np")]


def test_doctor_warns_on_unknown_versions_rows_but_fails_only_on_drift(capsys):
    calls = []
    code = aigp.main(["doctor", "--environment", "np", "--use-case", "uc1"],
                     tool=fakes(calls, unknown=["kit-hub:probe"]), session_factory=Session)
    out = capsys.readouterr().out.splitlines()
    assert "✓ live_state versions: no drift" in out and "- WARN live_state versions: 1 unknown: kit-hub:probe" in out
    assert code == 1  # only the fake host's failed credentials check


def test_plan_runs_plan_deploy_and_preflight_only(capsys):
    calls = []
    code = aigp.main(["plan", "--environment", "np", "--use-case", "uc1"], tool=fakes(calls, refuse=True),
                     session_factory=Session)
    assert code == 1
    assert calls[0] == ("plan-deploy", "--environment", "np", "--account", "fake-account", "--region", "fake-region",
                        "--stack", "aigp-console")
    assert "plan" not in {argv[0] for argv in calls}  # host.py plan uploads; aigp plan never calls it
    assert "✗ use_case_kit preflight: use-case onboarding preflight: use_case_onboarding" in capsys.readouterr().out


def test_explain_reads_the_owning_sources(capsys):
    kit = SimpleNamespace(READ_KINDS={"pin": "kit_pin_stale"})
    tool = {"use_case_kit": kit}.__getitem__
    assert aigp.main(["explain", "kit_pin_stale"], tool=tool) == 0
    assert "use_case_kit.py onboarding_preflight check pin" in capsys.readouterr().out
    assert aigp.main(["explain", "lambda_tool_aigp_missing"], tool=tool) == 0  # a preflight-modes.yaml refusal code
    assert "family use_case_onboarding" in capsys.readouterr().out
    assert aigp.main(["explain", "registry_artifact_differs"], tool=tool) == 0  # the hook-up registry gate
    assert "hub:registry_approved" in capsys.readouterr().out
    assert aigp.main(["explain", "409"], tool=tool) == 0  # route HTTPException details
    assert "The bundle head moved. Reload and retry." in capsys.readouterr().out
    assert aigp.main(["explain", "no_such_code"], tool=tool) == 1


def test_up_promote_and_init_pass_through_to_their_owning_tool():
    calls = []

    def module(name):
        return SimpleNamespace(main=lambda argv: calls.append((name, argv)) or 0)

    for argv in (["up", "--stage", "dev"], ["promote", "--to", "prod"], ["init", "--template", "hello"]):
        assert aigp.main(argv, tool=module) == 0
    assert calls == [("aigp_up", ["up", "--stage", "dev"]), ("aigp_up", ["promote", "--to", "prod"]),
                     ("use_case_kit", ["init", "--template", "hello"])]


def test_status_reads_only_the_register_and_marks_pending_attempts(capsys, tmp_path):
    attempt = SimpleNamespace
    state = SimpleNamespace(
        refreshed_at="2026-11-15T15:00:00Z",
        kit_pins={"probe": SimpleNamespace(use_case_ref="use-case:probe", commit="235c06a00e4f8f90",
                                           control_bundle_ref="hub:np@3")},
        hookup_attempts={
            "a": attempt(use_case_ref="use-case:probe", stage="dev", attempt_seq=1, status="FAILED",
                         execution_arn="arn:1", receipt={"failure": "registry_record_not_approved"}),
            "b": attempt(use_case_ref="use-case:probe", stage="dev", attempt_seq=2, status="RUNNING",
                         execution_arn="arn:2", receipt=None)},
        bundle_heads={"hub:np": SimpleNamespace(version=4, bundle_digest="sha256:" + "f" * 64)},
        policy_engines={"gw": SimpleNamespace(mode="ENFORCE", policies={
            "permit_x": SimpleNamespace(enforcement_mode="ACTIVE"),
            "tool_rate_limit_x": SimpleNamespace(enforcement_mode="LOG_ONLY")})})
    modules = status_modules(tmp_path, state)
    assert aigp.main(["status", "--environment", "np"], tool=modules.__getitem__) == 0
    out = capsys.readouterr().out
    assert "dev: attempt 2 RUNNING (pending) arn:2" in out and "attempt 1" not in out
    assert "head hub:np: v4" in out and "1 LOG_ONLY policies waiting: tool_rate_limit_x" in out


live_runner = aigp.load("live_runner")
EMPTY = SimpleNamespace(refreshed_at=None, kit_pins={}, hookup_attempts={}, bundle_heads={}, policy_engines={})


def status_modules(tmp_path, state=EMPTY):
    path = tmp_path / "live" / "np" / "live-state.json"
    register = SimpleNamespace(for_environment=lambda env: SimpleNamespace(path=path, load=lambda: state))
    return {"live_state": SimpleNamespace(Register=register), "live_runner": live_runner,
            "np_acceptance": SimpleNamespace(TERMINAL=("SUCCEEDED", "FAILED", "TIMED_OUT", "ABORTED"))}


def record(tmp_path, *lines):
    config = {"environment": "np", "live_runner": {"receipts_dir": str(tmp_path / "live")}}
    for kind, step, key in lines:
        live_runner.record_execution(config, kind, step, key)


def test_status_counts_a_repeated_plan_in_its_round_and_only_there(capsys, tmp_path):
    record(tmp_path, ("round", "", "a" * 40), ("plan", "console", "sha256:1"), ("preflight", "aigp-console", "k"),
           ("plan", "console", "sha256:1"), ("deploy", "console", "sha256:1"),
           ("round", "", "b" * 40), ("plan", "console", "sha256:2"), ("plan", "role-final", "sha256:2"))
    assert aigp.main(["status", "--environment", "np"], tool=status_modules(tmp_path).__getitem__) == 0
    first, second = [text for text in capsys.readouterr().out.splitlines() if text.startswith("round ")]
    assert "1 repeats: plan console" in first and "1 stack deploys: console" in first
    # Another fingerprint, or another step with the same key, is new work; a plan-only round deploys no stack.
    assert "0 repeats" in second and "0 stack deploys" in second and "2 plan" in second


def test_status_reports_an_unreadable_ledger_as_unknown_and_fails(capsys, tmp_path):
    record(tmp_path, ("round", "", "a" * 40), ("plan", "console", "sha256:1"))
    ledger = tmp_path / "live" / "np" / live_runner.EXECUTIONS
    ledger.write_text(ledger.read_text() + "{not json\n")
    assert aigp.main(["status", "--environment", "np"], tool=status_modules(tmp_path).__getitem__) == 1
    out = capsys.readouterr().out
    assert "rounds: unknown" in out and "line 3" in out and "0 repeats" not in out


def test_an_unknown_execution_kind_is_refused_before_it_is_written(tmp_path):
    with pytest.raises(ValueError, match="unknown execution kind"):
        record(tmp_path, ("retry", "console", "k"))
    assert not (tmp_path / "live" / "np" / live_runner.EXECUTIONS).exists()
