"""The DynamoDB authority writer puts the aggregate, authority and audit item in one transaction."""

from datetime import UTC, datetime, timedelta

from agentic_harness.shared.identity import AuditEvent, RunAuthority
from agentic_harness.shared.identity.aws import DynamoDBAuthorityTransactionWriter
from agentic_harness_testing.aws_shapes import shaped


@shaped("dynamodb")
class _Client:
    def __init__(self):
        self.request = None

    def transact_write_items(self, **request):
        self.request = request


def test_initial_authority_transaction_contains_aggregate_authority_and_audit():
    client = _Client()
    writer = DynamoDBAuthorityTransactionWriter(client)
    now = datetime.now(UTC)
    authority = RunAuthority(
        authority_id="ra-1",
        authority_version=1,
        job_id="job-1",
        application_id="app-1",
        tenant_id="tenant-1",
        initiating_principal_key="principal-1",
        purpose="test",
        expires_at=now + timedelta(hours=1),
    )
    audit = AuditEvent(
        event_id="event-1",
        event_type="run_authority.issued",
        action="authority:issue",
        resource_type="Application",
        resource_key="app-1",
        outcome="ALLOW",
        reason_class="initial_application_authority",
    )

    writer.put_initial(
        aggregate_table_name="applications",
        aggregate_item={"application_id": "app-1", "record": "{}"},
        aggregate_key_name="application_id",
        authority_table_name="authorities",
        authority=authority,
        audit_table_name="audit",
        audit_event=audit,
        client_request_token="app1-authority1",
    )

    assert client.request["ClientRequestToken"] == "app1-authority1"
    writes = client.request["TransactItems"]
    assert [write["Put"]["TableName"] for write in writes] == [
        "applications",
        "authorities",
        "audit",
    ]
    assert writes[0]["Put"]["ConditionExpression"] == ("attribute_not_exists(application_id)")
    assert writes[1]["Put"]["Item"]["authority_id"] == {"S": "ra-1"}
    assert writes[2]["Put"]["Item"]["event_id"] == {"S": "event-1"}
