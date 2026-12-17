"""``aigp up`` and ``aigp promote``: the onboarding chain of existing commands (proposal sections 4 and 10).

- ``up --stage <first CD stage>``: ``live_state.py refresh``, the register must hold a pushed image for the kit,
  ``use_case_kit.py use-case-bundle``, ``use_case_kit.py hookup-request`` (preflights, docs and reader checks), then
  the ``np_console.py hookup-prepare`` Console call.
- ``promote --to <stage>``: refresh, the promotion evidence (the register's latest SUCCEEDED attempt of the stage
  before and the request it names, same kit digest), the copy of that stage's approved Agent Registry records into the next stage's
  registry as submitted records, a wait until a Control approver approved those copies, then the prepare of that
  stage's request (all three in ``np_acceptance.promotion_request``, the one owner ``check_promotion`` shares).

Both then wait for a second person to approve (np.toml ``[np_acceptance.deadlines_seconds] approval``), poll the Step
Functions execution to a terminal state (``hookup``) and print the receipt, or the flow's error and ``aigp explain``.
This tool never approves; any refusal stops the chain (exit 2), a failed or unknown run exits 1.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace


def _tool(name: str):
    spec = importlib.util.spec_from_file_location(f"aigp_up_{name}", Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


np_console = _tool("np_console")
kit = _tool("use_case_kit")
acceptance, runner, live_state = np_console.acceptance, np_console.runner, np_console.live_state
REFUSALS = (runner.Refused, kit.StepRefused, kit.KitRefused, live_state.LiveStateError,
            kit.live_state().LiveStateError)


def wait_for_approval(steps, ref: str, settings: dict, *, sleep=time.sleep) -> dict:
    """Poll until a second person approved (the Console started the execution) or the approval deadline passes."""
    print(f"waiting for a second person to approve hookup: {ref}", flush=True)
    for _ in range(max(1, settings["deadlines_seconds"]["approval"] // settings["poll_seconds"])):
        view = steps.status(ref)
        if view.get("status") != "NOT_STARTED":
            return view
        sleep(settings["poll_seconds"])
    raise runner.Refused(f"{ref} was not approved within {settings['deadlines_seconds']['approval']} s")


def wait_for_execution(steps, ref: str, settings: dict, *, sleep=time.sleep) -> dict:
    for _ in range(max(1, settings["deadlines_seconds"]["hookup"] // settings["poll_seconds"])):
        view = steps.status(ref)
        if str(view.get("status")).upper() in acceptance.TERMINAL:
            return view
        sleep(settings["poll_seconds"])
    return {**view, "status": "UNKNOWN", "reason": "the hook-up deadline passed"}


def finish(steps, view: dict, settings: dict, *, sleep=time.sleep) -> int:
    """Shared tail of up and promote: approval wait, execution poll, receipt or error."""
    ref = view["hookup_ref"]
    wait_for_approval(steps, ref, settings, sleep=sleep)
    view = wait_for_execution(steps, ref, settings, sleep=sleep)
    if view.get("status") == "SUCCEEDED":
        print(json.dumps(view, sort_keys=True, default=str))
        return 0
    print(f"FAILED: {ref} ended {view.get('status')}: {steps.error(view)}", file=sys.stderr)
    print(f"next: aigp explain {ref}", file=sys.stderr)
    return 1


def up(steps, stage: str, settings: dict, *, sleep=time.sleep) -> int:
    if stage != steps.first_stage():
        raise runner.Refused(f"up deploys the first CD stage {steps.first_stage()}; use aigp promote --to {stage}")
    steps.refresh()
    steps.require_image()
    steps.bundle()
    receipt = steps.hookup_request()
    return finish(steps, steps.prepare(Path(receipt["request"])), settings, sleep=sleep)


def promote(steps, stage: str, settings: dict, *, sleep=time.sleep) -> int:
    if stage not in steps.promotion_stages():
        raise runner.Refused(f"{stage} is not a promotion stage of the hub (it promotes to {steps.promotion_stages()})")
    steps.refresh()
    return finish(steps, steps.prepare_promotion(stage), settings, sleep=sleep)


class Steps:
    """The real chain: each step is the existing tool function (no new deploy logic)."""

    def __init__(self, environment: str, use_case: str, *, visible: bool = False, session_factory=None):
        import boto3

        self.config = live_state.environment_config(environment)
        self.record = kit.use_case_record(self.config, use_case)
        self.register = live_state.Register.for_environment(environment)
        self.session = (session_factory or boto3.Session)(region_name=self.config["region"])
        self.desk = np_console.console(self.config, self.register, visible=visible)
        stacks, settings = self.config["stacks"], self.config["np_acceptance"]
        # Each request gets a folder of its own (use case, stage, attempt); the register names the latest (T4.3).
        self.wave_dir = np_console.ROOT / self.config["live_runner"]["receipts_dir"] / settings["wave"]
        self.args = SimpleNamespace(
            environment=environment, region=self.config["region"], console_stack=stacks["console"],
            gateway_stack=stacks["gateway_foundation"], hookup_stack=settings["hookup_stack"],
            scope_ref=live_state.hub_value(self.config, "scope_ref"), kit_dir=None, use_case=use_case,
            application_ref=self.record["application_ref"], out=None)
        self.ctx = SimpleNamespace(console=self.desk, settings=settings,
                                   aws=lambda name: self.session.client(name, config=runner.CLIENT_CONFIG))

    def first_stage(self) -> str:
        return live_state.cd_stages(self.config)[0]

    def promotion_stages(self) -> tuple[str, ...]:
        return live_state.cd_stages(self.config)[1:]  # the hub's CD stages after the first (no copy here)

    def refresh(self):
        return live_state.refresh_as_caller(self.register, self.session, self.config)

    def require_image(self):
        _manifest, repository = kit.load_manifest(kit.kit_dir(self.args), self.config)
        try:
            return self.register.latest_image(repository)
        except live_state.LiveStateError as error:
            raise runner.Refused(f"the register has no image for {repository} ({error}); build and push the kit "
                                 "image (batch steps np-build-image, np-push-image), then rerun aigp up") from None

    def bundle(self) -> dict:
        args = SimpleNamespace(**{**vars(self.args), "out": kit.kit_dir(self.args).parent / "build"})
        return kit.use_case_bundle(self.session, args)

    def hookup_request(self) -> dict:
        stage = self.first_stage()
        attempt = self.register.next_attempt_seq(self.record["use_case_ref"], stage)  # the number hookup_request takes
        out = self.wave_dir / f"{self.args.use_case}-{stage}-{attempt}"
        return kit.hookup_request(self.session, SimpleNamespace(**{**vars(self.args), "out": out}))

    def prepare(self, request: Path) -> dict:
        return np_console.hookup_prepare(self.config, self.register, self.desk, request)

    def prepare_promotion(self, stage: str) -> dict:
        from aigp_console_api.onboarding.promotion import PromotionRefused, previous_stage

        use_case = self.record["use_case_ref"]
        try:
            before = previous_stage(live_state.cd_stages(self.config), stage)
        except PromotionRefused as error:
            raise runner.Refused(str(error)) from None
        if before is None:
            raise runner.Refused(f"{stage} is the first stage; use aigp up --stage {stage}")
        # The register owns the latest attempt and its request (finding 39): never a folder scan or a capped probe.
        evidence = self.register.latest_attempt(use_case, before)
        path = Path(evidence.request) if evidence.request else None
        if path is None or not path.is_file():
            raise runner.Refused(f"hookup_attempts.{evidence.hookup_ref}.request names no file ({evidence.request}); "
                                 "run aigp up to record a request with its attempt")
        request = json.loads(path.read_text(encoding="utf-8"))
        if acceptance.request_kit_digest(request) != evidence.kit_digest:
            raise runner.Refused(f"{path} holds another kit than hookup_attempts.{evidence.hookup_ref} "
                                 f"({evidence.kit_digest})")
        attempt = self.register.next_attempt_seq(use_case, stage)
        target = path.parent / f"hookup-request-{stage}-{attempt}.json"
        acceptance.promotion_request(  # writes target (the staged request) before its approver wait
            self.ctx, request, stage, attempt,
            acceptance.stage_records(self.session, self.config, self.register, path, request),
            before=before, kit_digest=evidence.kit_digest, staged_path=target)
        ref = f"hookup:{use_case}:{stage}:{attempt}"
        self.register.record("hookup_attempts", ref, live_state.HookupAttemptRecord, hookup_ref=ref,
                             use_case_ref=use_case, stage=stage, attempt_seq=attempt,
                             kit_digest=evidence.kit_digest, status="requested", request=str(path))
        return self.prepare(target)

    def status(self, ref: str) -> dict:
        code, view, _ = self.desk.call("preparer", "GET", f"/v1/execute/hookups/{ref}")
        if code >= 400:
            raise runner.Refused(f"GET {ref} answered {code}: {json.dumps(view)[:4000]}")
        np_console.record(self.register, ref, view)
        return view

    def error(self, view: dict) -> str:
        if not view.get("execution_arn"):
            return view.get("reason") or "no execution"
        found = self.session.client("stepfunctions", config=runner.CLIENT_CONFIG).describe_execution(
            executionArn=view["execution_arn"])
        return f"{found.get('error') or '-'}: {(found.get('cause') or view.get('reason') or '')[:4000]}"


def main(argv=None, *, steps_factory=Steps, sleep=time.sleep) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("up", "promote"):
        command = commands.add_parser(name)
        command.add_argument("--environment", required=True, help="Environment data file apps/console/infra/config/<name>.toml")
        command.add_argument("--use-case", default="probe", help="the [[use_cases]] id")
        command.add_argument("--visible", action="store_true", help="show the browser while a test user signs in")
        if name == "up":
            command.add_argument("--stage", required=True)
        else:
            command.add_argument("--to", dest="stage", required=True, help="a later hub CD stage")
    args = parser.parse_args(argv)
    try:
        steps = steps_factory(args.environment, args.use_case, visible=args.visible)
        settings = steps.config["np_acceptance"]
        return (up if args.command == "up" else promote)(steps, args.stage, settings, sleep=sleep)
    except REFUSALS as refused:
        print(f"STOP: {refused}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
