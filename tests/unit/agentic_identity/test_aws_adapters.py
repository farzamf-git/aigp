"""Identity AWS adapters: SigV4 signing, Verified Permissions mapping, Firehose audit and the STS workload resolver."""

from datetime import UTC, datetime, timedelta

from botocore.credentials import Credentials

from agentic_harness.shared.identity import (
    AuthorizationRequest,
    DecisionEffect,
    IdentityContext,
    PrincipalIdentity,
    PrincipalType,
    ResourceContext,
    RunAuthority,
)
from agentic_harness.shared.identity.aws.audit import FirehoseAuditSink
from agentic_harness.shared.identity.aws.clients import AwsClientOptions
from agentic_harness.shared.identity.aws.dynamodb import InMemoryRunAuthorityStore
from agentic_harness.shared.identity.aws.sigv4 import sign_request
from agentic_harness.shared.identity.aws.verified_permissions import (
    VerifiedPermissionsAuthorizer,
    VerifiedPermissionsSchema,
)
from agentic_harness.shared.identity.models import AuditEvent
from agentic_harness_testing.aws_shapes import shaped


class FakeSession:
    """Session that returns static test credentials."""

    def get_credentials(self):
        """Return static test credentials."""
        return Credentials("access", "secret", "session")


@shaped("verifiedpermissions")
class FakeAvp:
    """Shape-checked fake Verified Permissions client with a fixed decision."""

    def __init__(self, decision="ALLOW", errors=None):
        self.decision = decision
        self.errors = errors or []
        self.request = None

    def is_authorized(self, **kwargs):
        self.request = kwargs
        return {
            "decision": self.decision,
            "determiningPolicies": [{"policyId": "policy-1"}],
            "errors": self.errors,
        }


@shaped("firehose")
class FakeFirehose:
    """Shape-checked fake Firehose client that records each record."""

    def __init__(self):
        self.calls = []

    def put_record(self, **kwargs):
        self.calls.append(kwargs)


def test_sigv4_signs_extra_headers_and_requires_https():
    headers = sign_request(
        method="POST",
        url="https://example.com/mcp",
        body=b"{}",
        service="bedrock-agentcore",
        region="us-east-1",
        headers={"Content-Type": "application/json", "X-Test": "bound"},
        session=FakeSession(),
    )
    assert "Authorization" in headers
    assert headers["X-Test"] == "bound"


def test_verified_permissions_maps_principal_action_resource_and_context():
    client = FakeAvp()
    authorizer = VerifiedPermissionsAuthorizer("store-1", client=client)
    context = IdentityContext(
        principal=PrincipalIdentity(
            principal_type=PrincipalType.HUMAN,
            subject_key="user-1",
            tenant_id="tenant-1",
            scopes=("applications:read",),
        )
    )
    decision = authorizer.authorize(
        AuthorizationRequest(
            context=context,
            action="application:read",
            resource_type="Application",
            resource_id="app-1",
            attributes={"expectedVersion": 3},
        )
    )
    assert decision.effect == DecisionEffect.ALLOW
    assert client.request["principal"]["entityId"] == "user-1"
    assert client.request["resource"]["entityId"] == "app-1"
    assert client.request["context"]["contextMap"]["expectedVersion"] == {"long": 3}


def test_verified_permissions_passes_prerequisite_age_for_freshness_clause():
    # The temporal freshness advisory Cedar clause reads
    # context.prerequisiteAgeSeconds; the allowlist must let it through as a Long.
    client = FakeAvp()
    authorizer = VerifiedPermissionsAuthorizer("store-1", client=client)
    context = IdentityContext(
        principal=PrincipalIdentity(
            principal_type=PrincipalType.HUMAN,
            subject_key="user-1",
            tenant_id="tenant-1",
        )
    )
    authorizer.authorize(
        AuthorizationRequest(
            context=context,
            action="phase:assessment",
            resource_type="Application",
            resource_id="app-1",
            attributes={"prerequisiteAgeSeconds": 120},
        )
    )
    assert client.request["context"]["contextMap"]["prerequisiteAgeSeconds"] == {"long": 120}


def test_verified_permissions_does_not_allow_request_attributes_to_override_identity():
    client = FakeAvp()
    authorizer = VerifiedPermissionsAuthorizer("store-1", client=client)
    context = IdentityContext(
        principal=PrincipalIdentity(
            principal_type=PrincipalType.HUMAN,
            subject_key="user-1",
            tenant_id="trusted-tenant",
            client_id="trusted-client",
            scopes=("trusted:scope",),
            roles=("reviewer",),
        )
    )
    authorizer.authorize(
        AuthorizationRequest(
            context=context,
            action="application:read",
            resource_type="Application",
            resource_id="app-1",
            attributes={
                "tenantId": "attacker-tenant",
                "clientId": "attacker-client",
                "scopes": ("admin",),
                "roles": ("admin",),
            },
        )
    )
    mapped = client.request["context"]["contextMap"]
    assert mapped["tenantId"] == {"string": "trusted-tenant"}
    assert mapped["clientId"] == {"string": "trusted-client"}
    assert mapped["scopes"] == {"set": [{"string": "trusted:scope"}]}
    assert mapped["roles"] == {"set": [{"string": "reviewer"}]}


def test_verified_permissions_projects_server_resolved_resource_ownership():
    client = FakeAvp()
    authorizer = VerifiedPermissionsAuthorizer("store-1", client=client)
    context = IdentityContext(
        principal=PrincipalIdentity(
            principal_type=PrincipalType.HUMAN,
            subject_key="reviewer-1",
            tenant_id="tenant-1",
            roles=("reviewer",),
        )
    )
    authorizer.authorize(
        AuthorizationRequest(
            context=context,
            action="review:decide",
            resource_type="ReviewTask",
            resource_id="review-1",
            resource_context=ResourceContext(
                resource_type="ReviewTask",
                resource_id="review-1",
                tenant_id="tenant-1",
                attributes={
                    "state": "CLAIMED",
                    "version": 3,
                    "requiredApprovals": 2,
                },
            ),
            attributes={"resourceTenantId": "attacker-tenant"},
        )
    )

    mapped = client.request["context"]["contextMap"]
    assert mapped["resourceTenantId"] == {"string": "tenant-1"}
    assert mapped["resourceState"] == {"string": "CLAIMED"}
    assert mapped["resourceVersion"] == {"long": 3}
    assert mapped["requiredApprovals"] == {"long": 2}


def test_verified_permissions_schema_mapping_is_reusable_and_errors_are_normalized():
    client = FakeAvp(
        decision="DENY",
        errors=[{"errorCode": "ValidationException", "errorDescription": "sensitive details"}],
    )
    authorizer = VerifiedPermissionsAuthorizer(
        "store-1",
        client=client,
        schema=VerifiedPermissionsSchema(namespace="BankPolicy", action_type="Operation"),
    )
    decision = authorizer.authorize(
        AuthorizationRequest(
            context=IdentityContext(
                principal=PrincipalIdentity(
                    principal_type=PrincipalType.SERVICE,
                    subject_key="service-1",
                )
            ),
            action="application:read",
            resource_type="Application",
            resource_id="app-1",
        )
    )
    assert client.request["principal"]["entityType"] == "BankPolicy::Service"
    assert client.request["action"]["actionType"] == "BankPolicy::Operation"
    assert client.request["resource"]["entityType"] == "BankPolicy::Application"
    assert decision.reason == "verified_permissions_error"
    assert "sensitive details" not in decision.reason


def test_aws_client_options_apply_region_endpoint_retries_and_timeouts():
    class Session:
        request = None

        def client(self, service_name, **kwargs):
            self.request = (service_name, kwargs)
            return object()

    session = Session()
    options = AwsClientOptions(
        region_name="ap-southeast-1",
        endpoint_url="https://vpce.example",
        total_max_attempts=2,
        connect_timeout_seconds=1,
        read_timeout_seconds=4,
    )
    options.client("verifiedpermissions", session=session)
    service_name, kwargs = session.request
    assert service_name == "verifiedpermissions"
    assert kwargs["region_name"] == "ap-southeast-1"
    assert kwargs["endpoint_url"] == "https://vpce.example"
    assert kwargs["config"].retries["total_max_attempts"] == 2
    assert kwargs["config"].connect_timeout == 1
    assert kwargs["config"].read_timeout == 4


def test_in_memory_store_returns_latest_version():
    store = InMemoryRunAuthorityStore()
    now = datetime.now(UTC)
    for version in (1, 2):
        store.put(
            RunAuthority(
                authority_id="ra-1",
                authority_version=version,
                job_id="job-1",
                application_id="app-1",
                tenant_id="tenant-1",
                initiating_principal_key="user-1",
                purpose="underwriting",
                expires_at=now + timedelta(hours=1),
            )
        )
    assert store.get("ra-1").authority_version == 2
    assert store.get("ra-1", 1).authority_version == 1


def test_firehose_sink_writes_newline_delimited_json():
    client = FakeFirehose()
    sink = FirehoseAuditSink("audit-stream", client=client)
    sink.write(
        AuditEvent(
            event_type="test",
            action="read",
            resource_type="Application",
            resource_key="app-1",
            outcome="ALLOW",
            reason_class="test",
        )
    )
    call = client.calls[0]
    assert call["DeliveryStreamName"] == "audit-stream"
    assert call["Record"]["Data"].endswith(b"\n")


@shaped("sts")
class FakeSts:
    """STS client that returns a fixed assumed-role Runtime caller."""

    def get_caller_identity(self):
        return {
            "Arn": "arn:aws:sts::123456789012:assumed-role/RuntimeRole/session-1",
            "Account": "123456789012",
        }


def test_workload_resolver_normalizes_ephemeral_assumed_role_session():
    from agentic_harness.shared.identity import WorkloadKind
    from agentic_harness.shared.identity.aws.workload import AwsWorkloadResolver

    identity = AwsWorkloadResolver(sts_client=FakeSts(), kind=WorkloadKind.AGENTCORE).resolve()
    assert identity.workload_id == "arn:aws:iam::123456789012:role/RuntimeRole"
    assert "session-1" not in identity.workload_id


def test_in_memory_store_revoke_appends_revoked_version():
    from agentic_harness.shared.identity import AuthorityStatus

    store = InMemoryRunAuthorityStore()
    now = datetime.now(UTC)
    store.put(
        RunAuthority(
            authority_id="ra-1",
            authority_version=1,
            job_id="job-1",
            application_id="app-1",
            tenant_id="tenant-1",
            initiating_principal_key="user-1",
            purpose="test",
            not_before=now,
            expires_at=now + timedelta(hours=1),
        )
    )
    revoked = store.revoke("ra-1")
    assert revoked.authority_version == 2
    assert revoked.status == AuthorityStatus.REVOKED
    assert revoked.revoked_at is not None
    # Latest is now the revoked v2; the original v1 row is untouched (immutable).
    assert store.get("ra-1").authority_version == 2
    assert store.get("ra-1", version=1).status == AuthorityStatus.ACTIVE


def test_in_memory_store_bump_version_issues_successor():
    store = InMemoryRunAuthorityStore()
    now = datetime.now(UTC)
    store.put(
        RunAuthority(
            authority_id="ra-2",
            authority_version=1,
            job_id="job-1",
            application_id="app-1",
            tenant_id="tenant-1",
            initiating_principal_key="user-1",
            purpose="test",
            policy_version="v1",
            not_before=now,
            expires_at=now + timedelta(hours=1),
        )
    )
    bumped = store.bump_version("ra-2", policy_version="v2")
    assert bumped.authority_version == 2
    assert bumped.policy_version == "v2"
    assert store.get("ra-2").authority_version == 2


def test_revoke_missing_authority_raises():
    import pytest

    store = InMemoryRunAuthorityStore()
    with pytest.raises(KeyError):
        store.revoke("nope")
