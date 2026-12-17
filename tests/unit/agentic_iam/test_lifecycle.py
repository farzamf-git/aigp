"""Focused tests for provider-neutral IAM lifecycle orchestration."""

from agentic_harness_delivery.iam import (
    IamLifecycleService,
    IamOperationStatus,
    IamProfile,
    IamValidationError,
    RoleSpec,
)


class _Provider:
    def __init__(self):
        self.applied = []

    def account_id(self):
        return "123456789012"

    def get_role(self, _role_name):
        return None

    def upsert_role(self, spec, *, source_account):
        self.applied.append((spec.name, source_account))
        return f"arn:aws:iam::{source_account}:role/{spec.name}"

    def resolve_role_arn(self, role_name):
        return f"arn:aws:iam::123456789012:role/{role_name}"

    def delete_role(self, _role_name):
        return None

    def ensure_instance_profile(self, role_name):
        return role_name

    def delete_instance_profile(self, _profile_name):
        return None

    def attach_managed_policy(self, _role_name, _policy_arn):
        return None

    def simulate(self, _request):
        return ()


def _safe_role() -> RoleSpec:
    return RoleSpec(
        name="runtime",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="runtime",
        policy_statements=[
            {
                "Sid": "Invoke",
                "Effect": "Allow",
                "Action": ["bedrock:InvokeModel"],
                "Resource": "arn:aws:bedrock:*::foundation-model/example",
            }
        ],
    )


def test_lifecycle_validates_before_effect_and_emits_content_free_evidence() -> None:
    provider = _Provider()
    evidence = []
    service = IamLifecycleService(
        provider,
        profile=IamProfile.standard(),
        evidence_hook=evidence.append,
    )

    result = service.apply_role(_safe_role())

    assert provider.applied == [("runtime", "123456789012")]
    assert result.role_arn == "arn:aws:iam::123456789012:role/runtime"
    assert evidence[0].status is IamOperationStatus.APPLIED
    assert evidence[0].role_ref == "runtime"
    assert not hasattr(evidence[0], "policy_document")


def test_lifecycle_blocks_wildcard_passrole_before_provider_effect() -> None:
    provider = _Provider()
    service = IamLifecycleService(provider)
    role = RoleSpec(
        name="deployer",
        assumed_by="codebuild.amazonaws.com",
        description="deployer",
        policy_statements=[
            {
                "Sid": "Unsafe",
                "Effect": "Allow",
                "Action": ["iam:PassRole"],
                "Resource": "*",
            }
        ],
    )

    try:
        service.apply_role(role)
    except IamValidationError as error:
        assert "iam.passrole_wildcard" in str(error)
    else:
        raise AssertionError("wildcard PassRole should fail before apply")

    assert provider.applied == []


def test_placeholder_is_documented_but_not_provisioned() -> None:
    provider = _Provider()
    evidence = []
    service = IamLifecycleService(provider, evidence_hook=evidence.append)
    role = RoleSpec(
        name="future-workload",
        assumed_by="bedrock-agentcore.amazonaws.com",
        description="future",
    )

    result = service.apply_role(role)

    assert result.role_arn is None
    assert provider.applied == []
    assert evidence[0].status is IamOperationStatus.SKIPPED


def test_production_profile_requires_explicit_simulation_plan() -> None:
    provider = _Provider()
    service = IamLifecycleService(provider, profile=IamProfile.production())

    try:
        service.apply_role(_safe_role())
    except IamValidationError as error:
        assert "explicit expected simulation plan" in str(error)
    else:
        raise AssertionError("production apply should require an explicit simulation plan")

    assert provider.applied == []


def test_local_profile_is_plan_only() -> None:
    provider = _Provider()
    service = IamLifecycleService(provider, profile=IamProfile.local())

    plan = service.plan_role(_safe_role())
    assert plan.changes

    try:
        service.apply_role(_safe_role())
    except IamValidationError as error:
        assert "plan-only" in str(error)
    else:
        raise AssertionError("local profile must not mutate IAM")

    assert provider.applied == []
