"""Learning after a real np hook-up (deploy readiness, track C): which actions the stage role used that it lacks.

- ``start --environment np --hookup-ref hookup:<use case>:<stage>:<attempt>``: reads the attempt's execution from
  the live-state register, the run's window from ``DescribeExecution``, the stage role from the register (the
  use case's record ``stage_service_role_arns`` entry for the attempt's stage) and a multi-Region trail from
  ``DescribeTrails``, then starts IAM Access Analyzer policy generation on that window for that role.
- ``collect`` (same flags): reads the generated policy and lists the actions used that the role's permissions
  lack (the IAM module's deploy-time permissions through tools/permissions.py when wired; until then the stage
  role's template statements).

Both write only the attempt's ``receipt.learning`` in the register. Owner decision 2026-11-11: the gaps are
listed in the receipt; nothing writes the IAM catalog and no PR is opened (``gaps`` is what a later auto-opened
PR takes). Runs only as the live-check role; AWS errors pass through unchanged.
"""

from __future__ import annotations

import argparse
import fnmatch
import importlib.util
import json
import sys
from datetime import timedelta
from pathlib import Path
from typing import Protocol

ROOT = Path(__file__).resolve().parents[4]
STAGE_ROLE_TEMPLATE = ROOT / "apps/console/infra/templates/stage-service-role.yaml"


def _client(session, name: str):
    from agentic_harness.shared.aws import sdk_config

    return session.client(name, config=sdk_config(connect_timeout=5, read_timeout=30))


def sibling_tool(name):
    spec = importlib.util.spec_from_file_location(f"aigp_console_{name}", Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


live_state = sibling_tool("live_state")


class Granted(Protocol):
    """Port onto the IAM module's permissions (tools/permissions.py): the actions a role is meant to hold."""

    def actions(self) -> frozenset[str]: ...


class TemplateGrants:
    """shortcut: the stage role's template Allow actions; use the module's deploy + overlay lines once it merges."""

    def __init__(self, path: Path = STAGE_ROLE_TEMPLATE):
        self.path = path

    def actions(self) -> frozenset[str]:
        from agentic_harness_delivery.iam.manifest.compiler import (
            _load_cloudformation,
            cloudformation_role_statements,
            statement_actions,
        )

        planned = sibling_tool("iam_render").rendered(self.path, load=_load_cloudformation)  # T3.5: rendered role
        statements = cloudformation_role_statements(planned["Resources"])["StageServiceRole"]
        return frozenset(action for item in statements if item.get("Effect", "Allow") == "Allow"
                         for action in statement_actions(item))


def generated_actions(response: dict) -> set[str]:
    actions = set()
    for item in response["generatedPolicyResult"].get("generatedPolicies") or ():
        for statement in json.loads(item["policy"]).get("Statement") or ():
            listed = statement.get("Action") or []
            actions.update([listed] if isinstance(listed, str) else listed)
    return actions


def lacking(used: set[str], granted: frozenset[str]) -> list[str]:
    """Used actions no granted pattern covers (IAM actions match case-insensitively)."""
    patterns = [item.lower() for item in granted]
    return sorted(action for action in used if not any(fnmatch.fnmatchcase(action.lower(), item) for item in patterns))


def _attempt(register, ref: str):
    attempt = register.require(f"hookup_attempts.{ref}", max_age=None)
    if not attempt.execution_arn:
        raise live_state.LiveStateError(f"{ref} has no execution yet; refresh after the flow started")
    return attempt


def _set_learning(register, ref: str, attempt, learning: dict) -> None:
    register.set(f"hookup_attempts.{ref}", attempt.model_copy(update={
        "receipt": {**(attempt.receipt or {}), "learning": learning}, "observed_at": register.clock()}))


def start(register, session, config: dict, ref: str) -> dict:
    attempt = _attempt(register, ref)
    execution = _client(session, "stepfunctions").describe_execution(executionArn=attempt.execution_arn)
    if execution["status"] == "RUNNING":
        raise live_state.LiveStateError(f"{ref} is still running; start learning after it ends")
    settings = config["hookup_learning"]
    from aigp_console_api.onboarding.hookup_lambda import iam_role_tags, record_stage_roles

    # The role the flow passes for this use case and stage (S3): its record's, not a stage list of its own.
    record = register.use_case_by_ref(attempt.use_case_ref, max_age=None)
    stage_role = record_stage_roles([(attempt.use_case_ref, record.stage_service_role_arns)],
                                    iam_role_tags(_client(session, "iam"))).get((attempt.use_case_ref, attempt.stage))
    if stage_role is None:
        raise live_state.LiveStateError(f"the hook-up flow passes no stage role for {attempt.use_case_ref} "
                                        f"{attempt.stage}")
    role = stage_role.arn
    trail = next((item["TrailARN"] for item in _client(session, "cloudtrail").describe_trails()["trailList"]
                  if item.get("IsMultiRegionTrail")), None)
    if trail is None:
        raise live_state.LiveStateError("no multi-Region trail: Access Analyzer has no CloudTrail to read")
    state = register.load()
    access_role = f"arn:aws:iam::{state.account}:role/{settings['access_role']}"
    window = {"startTime": execution["startDate"], "endTime": execution["stopDate"] + timedelta(minutes=15)}
    job = _client(session, "accessanalyzer").start_policy_generation(
        policyGenerationDetails={"principalArn": role}, clientToken=ref,
        cloudTrailDetails={"trails": [{"cloudTrailArn": trail, "allRegions": True}], "accessRole": access_role, **window})
    learning = {"job_id": job["jobId"], "role_arn": role, "trail_arn": trail,
                "window": [str(window["startTime"]), str(window["endTime"])], "status": "IN_PROGRESS"}
    _set_learning(register, ref, attempt, learning)
    return learning


def collect(register, session, ref: str, granted: Granted | None = None) -> dict:
    attempt = _attempt(register, ref)
    learning = dict((attempt.receipt or {}).get("learning") or {})
    if "job_id" not in learning:
        raise live_state.LiveStateError(f"{ref} has no learning job; run start first")
    response = _client(session, "accessanalyzer").get_generated_policy(jobId=learning["job_id"])
    learning["status"] = response["jobDetails"]["status"]
    if learning["status"] == "SUCCEEDED":
        used = generated_actions(response)
        learning.update(used=sorted(used), gaps=lacking(used, (granted or TemplateGrants()).actions()))
    _set_learning(register, ref, attempt, learning)
    return learning


def main(argv=None, *, session_factory=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["start", "collect"])
    parser.add_argument("--environment", required=True)
    parser.add_argument("--hookup-ref", required=True)
    args = parser.parse_args(argv)
    config = live_state.environment_config(args.environment)
    register = live_state.Register.for_environment(args.environment)
    if session_factory is None:
        import boto3

        session_factory = boto3.Session
    session = session_factory(region_name=config["region"])
    role = config["live_runner"]["live_check_role"]
    try:
        arn = _client(session, "sts").get_caller_identity()["Arn"]
        if f":assumed-role/{role}/" not in arn:
            raise live_state.LiveStateError(f"learning runs only as {role}, not {arn}")
        result = start(register, session, config, args.hookup_ref) if args.command == "start" else \
            collect(register, session, args.hookup_ref)
    except live_state.LiveStateError as failure:
        print(f"STOP: {failure}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
