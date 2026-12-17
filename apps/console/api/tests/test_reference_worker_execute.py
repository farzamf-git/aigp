"""Hermetic end-to-end run of the reference worker in demo mode: prepare, approve, execute, verify.

Fakes stand in for CloudFormation, STS, SSM and SQS. Only the signed artifact read (S3 + KMS) is
replaced, because prepare and execute share it and np already proves it. The run goes through
ConsoleWorker.handle, the same path the worker Lambda takes, so every step after approval runs here.
"""

from __future__ import annotations

import json
import tomllib
from datetime import timedelta
from pathlib import Path

import pytest

from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.contracts import JobState, ReleaseCandidate, utc_now
from aigp_console_api.demo_mode import DemoApprovalIssuer
from aigp_console_api.onboarding import leases
from aigp_console_api.providers.aws import reference
from aigp_console_api.providers.aws.reference import (
    ReferenceWorker,
    adoption_factory,
    reference_template,
)
from aigp_console_api.state import ConsoleState
from aigp_console_api.work import ConsoleWorker, ReviewService

NP = tomllib.loads((Path(__file__).resolve().parents[4] / "apps/console/infra/config/np.toml").read_text())
ACCOUNT, REGION = NP["account"], NP["region"]
STACK_NAME = "aigp-test-reference"
STACK = f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/{STACK_NAME}/stack-id"
CHANGE_SET = f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:changeSet/aigp-review/change-id"
ROLE = f"arn:aws:iam::{ACCOUNT}:role/reference-deployer"
WORKER = f"arn:aws:sts::{ACCOUNT}:assumed-role/ConsoleWorkerRole/worker"
QUEUE = f"https://sqs.{REGION}.amazonaws.com/{ACCOUNT}/{STACK_NAME}-data"
PARAMETER = f"/aigp/console/{STACK_NAME}/release"


class Waiter:
    """Waiter stub that returns at once."""
    def __init__(self, cloud, name):
        self.cloud, self.name = cloud, name

    def wait(self, **_):
        """Return at once."""
        return None


@shaped("sts", "cloudformation", "ssm", "sqs")
class Cloud:
    """One fake for every client the worker opens; it records the order of provider writes."""

    def __init__(self, old_template, change_failure=None):
        self.body = json.dumps(old_template)
        self.writes = []
        self.change_failure = change_failure
        self.marker = "release:old"
        self.messages = []
        self.request_body = None
        self.change_set = None
        self.created, self.updated = utc_now() - timedelta(days=1), utc_now() - timedelta(hours=1)

    # STS
    def get_caller_identity(self):
        """Return the worker identity."""
        return {"Arn": WORKER, "Account": ACCOUNT, "UserId": "worker", "ResponseMetadata": {"RequestId": "sts-request"}}

    # CloudFormation
    def describe_stacks(self, **_):
        """Describe the reference stack and its outputs."""
        return {"Stacks": [{"StackId": STACK, "StackName": STACK_NAME, "StackStatus": "UPDATE_COMPLETE",
                            "CreationTime": self.created, "LastUpdatedTime": self.updated,
                            "RoleARN": ROLE, "Parameters": [], "Tags": [], "Capabilities": [],
                            "Outputs": [{"OutputKey": "QueueUrl", "OutputValue": QUEUE},
                                        {"OutputKey": "ParameterName", "OutputValue": PARAMETER}]}]}

    def get_template(self, **kwargs):
        """Return the change set body or the stack body."""
        return {"TemplateBody": self.request_body if "ChangeSetName" in kwargs else self.body}

    def create_change_set(self, **kwargs):
        """Record the write and keep the change set."""
        self.writes.append("create_change_set")
        self.request_body = kwargs["TemplateBody"]
        self.change_set = {"StackId": STACK, "StackName": STACK_NAME, "ChangeSetId": CHANGE_SET,
                           "ChangeSetName": kwargs["ChangeSetName"], "Description": kwargs.get("Description", ""),
                           "Status": "CREATE_COMPLETE", "ExecutionStatus": "AVAILABLE", "CreationTime": utc_now(),
                           "Parameters": [], "Tags": kwargs.get("Tags", []), "Capabilities": [],
                           "Changes": [{"Type": "Resource", "ResourceChange": {
                               "LogicalResourceId": name, "ResourceType": kind, "Action": "Modify", "Replacement": "False"}}
                               for name, kind in (("ReleaseMarker", "AWS::SSM::Parameter"), ("DataQueue", "AWS::SQS::Queue"))]}
        return {"Id": CHANGE_SET, "StackId": STACK}

    def describe_change_set(self, **_):
        """Return the kept change set."""
        return dict(self.change_set)

    def get_waiter(self, name):
        """Return a waiter stub."""
        return Waiter(self, name)

    def execute_change_set(self, **_):
        """Record the write, raise the configured failure, else mark it complete."""
        self.writes.append("execute_change_set")
        if self.change_failure:
            raise self.change_failure
        self.change_set["ExecutionStatus"] = "EXECUTE_COMPLETE"
        self.body = self.request_body
        self.marker = json.loads(self.request_body)["Resources"]["ReleaseMarker"]["Properties"]["Value"]

    def delete_change_set(self, **_):
        """Record the write."""
        self.writes.append("delete_change_set")

    # SSM
    def get_parameter(self, **_):
        """Return the marker parameter."""
        return {"Parameter": {"Value": self.marker}}

    # SQS
    def get_queue_attributes(self, **_):
        """Report an SSE-enabled queue."""
        return {"Attributes": {"SqsManagedSseEnabled": "true", "VisibilityTimeout": "45"}}

    def send_message(self, **kwargs):
        """Queue the message."""
        self.messages.append({"Body": kwargs["MessageBody"], "MessageId": "message-1", "ReceiptHandle": "handle-1"})
        return {"MessageId": "message-1"}

    def receive_message(self, **_):
        """Return the queued messages."""
        return {"Messages": list(self.messages)}

    def delete_message(self, **_):
        """Clear the queue."""
        self.messages.clear()


class Session:
    """Fake boto3 session for the reference worker's services."""
    def __init__(self, cloud):
        self.cloud = cloud

    def client(self, service, **_):
        """Return the fake cloud for an allowed service."""
        assert service in {"sts", "cloudformation", "ssm", "sqs"}, service
        return self.cloud


class Dispatcher:
    """Fake command dispatcher that records commands."""
    def __init__(self):
        self.commands = []

    def dispatch(self, *, operation, detail):
        """Record the command and return a request ref."""
        self.commands.append((operation, detail))
        return f"request:{len(self.commands)}"


def run(monkeypatch, change_failure=None):
    """Run the reference worker against the fake cloud in demo mode."""
    monkeypatch.setenv("AIGP_HARDENING_MODE", "demo")
    monkeypatch.setenv("AIGP_CONSOLE_APPROVAL_ISSUER_ROLE", f"arn:aws:iam::{ACCOUNT}:role/ConsoleApiRole")
    state = ConsoleState()
    apply_adoption_bundle(state, adoption_factory())
    system = state.systems["system:reference"]
    artifact_ref = "s3://bucket/candidates/candidate-test.json?versionId=v1"
    candidate = ReleaseCandidate(candidate_ref="candidate-test", release_id="candidate-test", system_ref=system.system_ref,
        system_digest=system.digest, control_profile_ref=system.control_profile_ref,
        control_profile_digest=system.control_profile_digest, source_revision="sha:source", signature_ref="key:release",
        ci_profile_ref="ci:reference@1", state="certified", evidence_refs=(), created_at=utc_now(),
        artifact_ref=artifact_ref, artifact_digest="d" * 64)
    state.candidates[candidate.candidate_ref] = candidate
    cloud = Cloud(reference_template(STACK_NAME, "release:old"), change_failure)
    worker = object.__new__(ReferenceWorker)
    worker.session, worker.region, worker.account = Session(cloud), REGION, ACCOUNT
    worker.stack_name, worker.role_arn, worker.tags = STACK_NAME, ROLE, ()
    worker.approval_key = "key:approval"
    worker.artifact = lambda _candidate: {"template": reference_template(STACK_NAME, candidate.release_id)}
    dispatcher = Dispatcher()
    service = ReviewService(state, dispatcher, DemoApprovalIssuer())
    consumer = ConsoleWorker(state, worker)
    review = service.prepare(candidate.candidate_ref, reference.TARGET_REF, "actor:preparer", "prepare-1")
    consumer.handle(*dispatched(dispatcher))
    review = state.deployment_reviews[review.review_ref]
    assert review.state == "ready", review.failure
    service.approve(review.review_ref, review.plan_digest, "actor:approver", "decision:approve", "request:approve")
    service.execute(review.review_ref, review.plan_digest, "actor:preparer", "execute-1")
    return state, cloud, consumer, dispatcher, review.review_ref


def dispatched(dispatcher):
    """The last dispatched command."""
    operation, detail = dispatcher.commands[-1]
    return operation, detail


def test_demo_execution_deploys_verifies_and_frees_the_target(monkeypatch):
    state, cloud, consumer, dispatcher, ref = run(monkeypatch)
    consumer.handle(*dispatched(dispatcher))
    review = state.deployment_reviews[ref]
    assert review.state == "verified", review.failure
    assert cloud.writes == ["create_change_set", "execute_change_set"]  # executed change sets stay as history
    assert state.jobs[review.job_ref].state is JobState.SUCCEEDED
    assert leases.lease_ref(review.target_ref, reference.ENVIRONMENT) not in state.worker_documents


def test_a_failure_before_any_provider_change_leaves_the_target_free(monkeypatch):
    state, cloud, consumer, dispatcher, ref = run(monkeypatch)
    # The #795 failure: approval evidence the SDK rejects, raised after the approval check and before any change.
    consumer.adapter.approval_principal = lambda *_: ("issuer:not-an-arn", "request:approve")
    with pytest.raises(ValueError):
        consumer.handle(*dispatched(dispatcher))
    review = state.deployment_reviews[ref]
    assert review.state == "failed"
    assert cloud.writes == ["create_change_set"]
    assert leases.lease_ref(review.target_ref, reference.ENVIRONMENT) not in state.worker_documents


def test_a_failed_change_keeps_the_lease_until_a_new_attempt_finds_it_settled(monkeypatch):
    state, cloud, consumer, dispatcher, ref = run(monkeypatch, change_failure=RuntimeError("provider fault"))
    with pytest.raises(Exception):
        consumer.handle(*dispatched(dispatcher))
    review = state.deployment_reviews[ref]
    assert review.state == "failed"
    assert leases.lease_ref(review.target_ref, reference.ENVIRONMENT) in state.worker_documents
    # The holder's review is terminal and the stack settled: a new attempt takes the target over.
    worker = consumer.adapter
    fresh = review.model_copy(update={"review_ref": "deployment-review:next", "plan_digest": "e" * 64, "state": "executing"})
    taken = worker.environment_lease(state, fresh)
    assert taken.version > 1  # replaced the failed holder's lease, not a fresh first write
    # A running holder keeps it refused.
    state.deployment_reviews[ref] = review.model_copy(update={"state": "executing"})
    with pytest.raises(ValueError, match="Target is locked"):
        worker.environment_lease(state, review.model_copy(update={"plan_digest": "f" * 64}))


def test_reference_stack_tags_carry_every_required_tag_with_the_environment():
    """The worker's update replaces every stack tag: it must carry the tag policy's set, aigp:environment included."""
    from aigp_console_api.onboarding.hookup_flow import TAG_POLICY_FILE

    tags = {item.key: item.value for item in reference.reference_stack_tags("env-under-test")}
    policy = json.loads(TAG_POLICY_FILE.read_text(encoding="utf-8"))
    assert set(policy["required_tags"]) <= set(tags)
    assert tags["aigp:environment"] == "env-under-test" and tags["aigp:capability"] == "console-reference"
    assert "aigp:environment" not in {item.key for item in reference.reference_stack_tags("")}
