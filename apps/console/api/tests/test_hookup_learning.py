"""hookup_learning.py: Access Analyzer policy generation on a hook-up run's CloudTrail, gaps into the receipt.

Hermetic: a fake session. Attempt 5 used bedrock:ListTagsForResource, s3vectors:ListTagsForResource and
kms:GenerateDataKeyWithoutPlaintext, which the stage role lacked; collect lists exactly the lacking actions.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("aigp_console_hookup_learning",
                                              ROOT / "apps/console/infra/tools/hookup_learning.py")
learning = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = learning
spec.loader.exec_module(learning)
live_state = learning.live_state

NOW = datetime(2026, 11, 11, 3, 30, tzinfo=UTC)
REF = "hookup:use-case:probe:dev:5"
ROLE = "arn:aws:iam::111122223333:role/aigp-np-stage-dev-StageServiceRole-AbC"
TRAIL = "arn:aws:cloudtrail:us-east-1:111122223333:trail/org-trail"
CONFIG = {"hookup_learning": {"access_role": "aigp-np-access-analyzer"},
          "stack_steps": {"np-hookup": {"stack": "aigp-np-hookup"}}}
USED = ["bedrock:CreateGuardrail", "bedrock:ListTagsForResource", "kms:GenerateDataKeyWithoutPlaintext",
        "s3vectors:ListTagsForResource", "iam:CreateRole"]


class Session:
    def __init__(self, status="SUCCEEDED"):
        self.calls, self.status = [], status

    def client(self, name, **_):
        session = self

        class Client:
            def __getattr__(self, operation):
                def call(**kwargs):
                    session.calls.append((name, operation, kwargs))
                    return {
                        "describe_execution": {"status": "FAILED", "startDate": NOW - timedelta(minutes=33),
                                               "stopDate": NOW - timedelta(minutes=30)},
                        "describe_trails": {"trailList": [{"TrailARN": "arn:single", "IsMultiRegionTrail": False},
                                                          {"TrailARN": TRAIL, "IsMultiRegionTrail": True}]},
                        "start_policy_generation": {"jobId": "job-5"},
                        "list_role_tags": {"Tags": [{"Key": "aigp:use-case-ref", "Value": "use-case:probe"},
                                                    {"Key": "aigp:resource-prefix", "Value": "probe"}]},
                        "get_generated_policy": {"jobDetails": {"status": session.status}, "generatedPolicyResult": {
                            "generatedPolicies": [{"policy": json.dumps({"Statement": [{"Action": USED}]})}]}},
                    }[operation]
                return call
        return Client()


class Grants:
    def actions(self):
        return frozenset({"bedrock:CreateGuardrail", "IAM:*"})


@pytest.fixture
def register(tmp_path):
    live = live_state.Register(tmp_path / "np" / "live-state.json", "np", clock=lambda: NOW)
    live.record("hookup_attempts", REF, live_state.HookupAttemptRecord, hookup_ref=REF, use_case_ref="use-case:probe",
                stage="dev", attempt_seq=5, execution_arn="arn:exec:5", status="FAILED",
                receipt={"doctor": {"status": "failed"}})
    # The role is the one the use case's record names for the attempt's stage (no stage list in np.toml, T8.5).
    live.record("use_cases", "probe", live_state.UseCaseSnapshotRecord, use_case_ref="use-case:probe",
                application_ref="application:probe", version=1, kit_repository="https://example.com/kit.git",
                kit_commit="a" * 40, stage_service_role_arns=(ROLE,))
    live.update(lambda data: data.update(account="111122223333"))
    return live


def test_start_then_collect_lists_the_actions_the_stage_role_lacks_and_writes_nothing_else(register):
    session = Session()
    started = learning.start(register, session, CONFIG, REF)
    (call,) = [item for item in session.calls if item[1] == "start_policy_generation"]
    assert call[2]["policyGenerationDetails"] == {"principalArn": ROLE}
    details = call[2]["cloudTrailDetails"]
    assert details["trails"] == [{"cloudTrailArn": TRAIL, "allRegions": True}]
    assert details["accessRole"] == "arn:aws:iam::111122223333:role/aigp-np-access-analyzer"
    assert details["endTime"] - details["startTime"] == timedelta(minutes=18)  # the run plus CloudTrail's delivery lag
    assert started["job_id"] == "job-5"
    result = learning.collect(register, session, REF, granted=Grants())
    assert result["gaps"] == ["bedrock:ListTagsForResource", "kms:GenerateDataKeyWithoutPlaintext",
                              "s3vectors:ListTagsForResource"]
    receipt = register.require(f"hookup_attempts.{REF}", max_age=None).receipt
    assert receipt["doctor"] == {"status": "failed"} and receipt["learning"]["gaps"] == result["gaps"]
    assert {operation for _name, operation, _ in session.calls} == {  # no catalog, PR or IAM write
        "describe_execution", "list_role_tags", "describe_trails", "start_policy_generation", "get_generated_policy"}


def test_collect_before_the_job_finishes_records_the_status_without_gaps(register):
    learning.start(register, Session(), CONFIG, REF)
    assert "gaps" not in learning.collect(register, Session("IN_PROGRESS"), REF, granted=Grants())


def test_learning_refuses_a_running_or_unstarted_attempt(register):
    with pytest.raises(live_state.LiveStateError, match="no learning job"):
        learning.collect(register, Session(), REF, granted=Grants())
    session = Session()
    session.client = lambda name, real=session.client, **_: real(name) if name != "stepfunctions" else type(
        "C", (), {"describe_execution": lambda self, **_: {"status": "RUNNING"}})()
    with pytest.raises(live_state.LiveStateError, match="still running"):
        learning.start(register, session, CONFIG, REF)


def test_the_template_grants_read_the_stage_role_statements():
    granted = learning.TemplateGrants().actions()
    assert granted  # the template parses into Allow actions
    # #305 grants the attempt-5 gaps through the IAM and KMS modules (tools/permissions.py); an unknown action stays lacking
    assert learning.lacking({"kms:GenerateDataKeyWithoutPlaintext", "bedrock:ListTagsForResource"}, granted) == []
    assert learning.lacking({"example:NotGranted"}, granted) == ["example:NotGranted"]
