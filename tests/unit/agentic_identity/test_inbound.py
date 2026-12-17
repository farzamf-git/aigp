"""Inbound authentication contracts for trusted caller identity binding."""

import pytest

from agentic_harness.shared.identity import (
    IdentityProviderKind,
    PrincipalType,
    WorkloadIdentity,
    WorkloadKind,
)
from agentic_harness.shared.identity.errors import AuthenticationError
from agentic_harness.shared.identity.inbound import authenticate_api_key, authenticate_workload


def test_api_key_authentication_binds_configured_tenant():
    principal = authenticate_api_key(
        "secret",
        "secret",
        tenant_id="tenant-1",
    )

    assert principal.subject_key == "shared-api-key"
    assert principal.tenant_id == "tenant-1"
    assert principal.auth_method == "api_key"
    assert principal.identity_provider == IdentityProviderKind.API_KEY
    assert principal.authentication_evidence is not None


def test_api_key_authentication_still_fails_closed_before_binding_identity():
    with pytest.raises(AuthenticationError, match="invalid or missing API key"):
        authenticate_api_key(
            "wrong",
            "secret",
            tenant_id="tenant-1",
        )


def test_allowlisted_iam_workload_becomes_service_principal_without_external_idp():
    workload = WorkloadIdentity(
        workload_id="consumer-private-api",
        kind=WorkloadKind.IAM,
        role_arn="arn:aws:iam::123456789012:role/consumer-private-api",
        account_id="123456789012",
        region="us-east-1",
        attestation_source="sts:GetCallerIdentity",
    )

    principal = authenticate_workload(
        workload,
        allowed_workload_ids=(workload.role_arn,),
        security_domain_id="consumer-internal",
    )

    assert principal.principal_type == PrincipalType.SERVICE
    assert principal.identity_provider == IdentityProviderKind.AWS_IAM
    assert principal.security_domain_id == "consumer-internal"
    assert principal.tenant_id == "consumer-internal"
    assert principal.auth_method == "workload"
    assert principal.subject_key != workload.workload_id
    assert principal.authentication_evidence is not None
    assert principal.authentication_evidence.authentication_methods == ("workload_attestation",)


def test_allowlisted_agentcore_workload_preserves_agentcore_provider_family():
    workload = WorkloadIdentity(
        workload_id="supervisor-runtime",
        kind=WorkloadKind.AGENTCORE,
        agentcore_workload_arn=(
            "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/supervisor"
        ),
    )

    principal = authenticate_workload(
        workload,
        allowed_workload_ids=(workload.agentcore_workload_arn,),
        security_domain_id="consumer-internal",
    )

    assert principal.identity_provider == IdentityProviderKind.AGENTCORE
    assert principal.issuer_id == workload.agentcore_workload_arn


@pytest.mark.parametrize(
    ("workload", "allowed"),
    [
        (None, ("consumer-private-api",)),
        (
            WorkloadIdentity(
                workload_id="unexpected-workload",
                kind=WorkloadKind.IAM,
            ),
            (),
        ),
        (
            WorkloadIdentity(
                workload_id="unexpected-workload",
                kind=WorkloadKind.IAM,
            ),
            ("expected-workload",),
        ),
    ],
)
def test_workload_authentication_fails_closed_without_exact_attestation_match(
    workload,
    allowed,
):
    with pytest.raises(AuthenticationError):
        authenticate_workload(
            workload,
            allowed_workload_ids=allowed,
            security_domain_id="consumer-internal",
        )
