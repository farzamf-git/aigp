"""DynamoDB RunAuthority and audit-outbox adapters using native Python values."""

from __future__ import annotations

from agentic_harness.shared.identity.audit.models import AuditEvent
from agentic_harness.shared.identity.delegation.models import RunAuthority
from agentic_harness.shared.identity.integrations.aws.clients import AwsClientOptions


class InMemoryRunAuthorityStore:
    """Thread-light deterministic store for tests and isolated local development."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, int], RunAuthority] = {}

    def put(self, authority: RunAuthority) -> None:
        key = (authority.authority_id, authority.authority_version)
        if key in self._items:
            raise ValueError("RunAuthority version already exists")
        self._items[key] = authority

    def get(self, authority_id: str, version: int | None = None) -> RunAuthority | None:
        if version is not None:
            return self._items.get((authority_id, version))
        versions = [v for (item_id, v) in self._items if item_id == authority_id]
        return self._items.get((authority_id, max(versions))) if versions else None

    def revoke(self, authority_id: str, *, reason: str | None = None):
        latest = self.get(authority_id)
        if latest is None:
            raise KeyError(f"no RunAuthority {authority_id!r} to revoke")
        revoked = latest.revoked()
        self.put(revoked)
        return revoked

    def bump_version(self, authority_id: str, **changes):
        latest = self.get(authority_id)
        if latest is None:
            raise KeyError(f"no RunAuthority {authority_id!r} to bump")
        successor = latest.next_version(**changes)
        self.put(successor)
        return successor


class DynamoDBRunAuthorityStore:
    """Immutable versioned authority store backed by a DynamoDB table."""

    def __init__(
        self,
        table_name: str,
        *,
        dynamodb_resource=None,
        aws_options: AwsClientOptions | None = None,
        session=None,
    ) -> None:
        if dynamodb_resource is None:
            dynamodb_resource = (aws_options or AwsClientOptions()).resource(
                "dynamodb",
                session=session,
            )
        self._table = dynamodb_resource.Table(table_name)

    def put(self, authority: RunAuthority) -> None:
        from boto3.dynamodb.conditions import Attr

        self._table.put_item(
            Item={
                "authority_id": authority.authority_id,
                "authority_version": authority.authority_version,
                "status": authority.status.value,
                "job_id": authority.job_id,
                "application_id": authority.application_id,
                "tenant_id": authority.tenant_id,
                "expires_at": authority.expires_at.isoformat(),
                "authority_json": authority.model_dump_json(),
            },
            ConditionExpression=(
                Attr("authority_id").not_exists() & Attr("authority_version").not_exists()
            ),
        )

    def get(self, authority_id: str, version: int | None = None) -> RunAuthority | None:
        from boto3.dynamodb.conditions import Key

        if version is not None:
            item = self._table.get_item(
                Key={"authority_id": authority_id, "authority_version": version},
                ConsistentRead=True,
            ).get("Item")
        else:
            items = self._table.query(
                KeyConditionExpression=Key("authority_id").eq(authority_id),
                ScanIndexForward=False,
                Limit=1,
                ConsistentRead=True,
            ).get("Items", [])
            item = items[0] if items else None
        return RunAuthority.model_validate_json(item["authority_json"]) if item else None

    def revoke(self, authority_id: str, *, reason: str | None = None):
        """Append a REVOKED successor version; the conditional put guards races."""
        latest = self.get(authority_id)
        if latest is None:
            raise KeyError(f"no RunAuthority {authority_id!r} to revoke")
        revoked = latest.revoked()
        self.put(revoked)
        return revoked

    def bump_version(self, authority_id: str, **changes):
        """Append authority_version+1 with ``changes``; the conditional put guards races."""
        latest = self.get(authority_id)
        if latest is None:
            raise KeyError(f"no RunAuthority {authority_id!r} to bump")
        successor = latest.next_version(**changes)
        self.put(successor)
        return successor


class DynamoDBAuditOutboxSink:
    """Conditionally append an audit event to a stream-enabled outbox table."""

    def __init__(
        self,
        table_name: str,
        *,
        dynamodb_resource=None,
        aws_options: AwsClientOptions | None = None,
        session=None,
    ) -> None:
        if dynamodb_resource is None:
            dynamodb_resource = (aws_options or AwsClientOptions()).resource(
                "dynamodb",
                session=session,
            )
        self._table = dynamodb_resource.Table(table_name)

    def write(self, event: AuditEvent) -> None:
        from boto3.dynamodb.conditions import Attr

        self._table.put_item(
            Item={
                "event_id": event.event_id,
                "occurred_at": event.occurred_at.isoformat(),
                "event_type": event.event_type,
                "payload_json": event.model_dump_json(),
            },
            ConditionExpression=Attr("event_id").not_exists(),
        )


class DynamoDBAuthorityTransactionWriter:
    """Atomically create a host aggregate, initial authority, and audit event.

    The host supplies its own table name and native-Python aggregate item. This
    keeps application schema and partition-key design outside the reusable
    identity package while standardizing the security-critical transaction.
    """

    def __init__(self, dynamodb_client) -> None:
        from boto3.dynamodb.types import TypeSerializer

        self._client = dynamodb_client
        self._serializer = TypeSerializer()

    def _item(self, value: dict) -> dict:
        return {key: self._serializer.serialize(item) for key, item in value.items()}

    def put_initial(
        self,
        *,
        aggregate_table_name: str,
        aggregate_item: dict,
        aggregate_key_name: str,
        authority_table_name: str,
        authority: RunAuthority,
        audit_table_name: str,
        audit_event: AuditEvent,
        client_request_token: str,
    ) -> None:
        """Commit all initial identity state or none of it."""
        self._client.transact_write_items(
            TransactItems=[
                {
                    "Put": {
                        "TableName": aggregate_table_name,
                        "Item": self._item(aggregate_item),
                        "ConditionExpression": f"attribute_not_exists({aggregate_key_name})",
                    }
                },
                {
                    "Put": {
                        "TableName": authority_table_name,
                        "Item": self._item(
                            {
                                "authority_id": authority.authority_id,
                                "authority_version": authority.authority_version,
                                "status": authority.status.value,
                                "job_id": authority.job_id,
                                "application_id": authority.application_id,
                                "tenant_id": authority.tenant_id,
                                "expires_at": authority.expires_at.isoformat(),
                                "authority_json": authority.model_dump_json(),
                            }
                        ),
                        "ConditionExpression": (
                            "attribute_not_exists(authority_id) "
                            "AND attribute_not_exists(authority_version)"
                        ),
                    }
                },
                {
                    "Put": {
                        "TableName": audit_table_name,
                        "Item": self._item(
                            {
                                "event_id": audit_event.event_id,
                                "occurred_at": audit_event.occurred_at.isoformat(),
                                "event_type": audit_event.event_type,
                                "payload_json": audit_event.model_dump_json(),
                            }
                        ),
                        "ConditionExpression": "attribute_not_exists(event_id)",
                    }
                },
            ],
            ClientRequestToken=client_request_token,
        )
