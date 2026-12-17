"""DynamoDB-backed model maps for durable hosted Console state."""

from __future__ import annotations

import json
from collections.abc import Iterator, MutableMapping
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError
from pydantic import BaseModel

from agentic_harness.control_plane.routing import (
    TargetAvailabilityOverride,
)
from agentic_harness.core import ControlProfileManifest
from agentic_harness.core.gateway_policies import GatewayPolicySet
from agentic_harness.shared.aws import RetryMode, sdk_config
from aigp_console_api.contracts import (
    AgenticSystemManifest,
    ConsoleApproval,
    ConsoleDeploymentTarget,
    ConsoleEvent,
    ConsoleJob,
    ControlActivation,
    ControlDraft,
    ControlEvent,
    DeploymentReviewProjection,
    EvidenceProjection,
    HealthProjection,
    IdempotencyRecord,
    PromotionProjection,
    ReleaseCandidate,
    ReviewProjection,
    ScopeRef,
    WorkerDocument,
)
from aigp_console_api.control_bundles import HEAD_KIND, ControlBundleHead
from aigp_console_api.control_configuration_contracts import ControlConfigurationRecord
from aigp_console_api.enterprise_contracts import (
    ArchiveRecord,
    CandidateAvailability,
    CandidateNomination,
    EnterpriseGovernance,
    GovernanceFence,
    RuntimeObservation,
)
from aigp_console_api.observability_contracts import Finding
from aigp_console_api.operations_contracts import BuildSetup
from aigp_console_api.qualification import ReleaseEvent, ReleaseRecord
from aigp_console_api.spokes import SpokeRecord
from aigp_console_api.state import ConsoleState
from aigp_console_api.use_case_registry import BindingPlan, UseCaseDeletion, UseCaseRecord


class DynamoModelMap[ModelT: BaseModel](MutableMapping[str, ModelT]):
    """Small mapping adapter over one partition in a shared DynamoDB table."""

    def __init__(self, table, *, kind: str, model: type[ModelT],
                 partitions: dict[str, str] | None = None) -> None:
        self._table = table
        self._kind = kind
        self._model = model
        self._partitions = partitions or {}

    def partition(self, key: str) -> str:
        """Return the partition a key belongs to, from its prefix."""
        return next((kind for prefix, kind in self._partitions.items()
                     if key.startswith(prefix)), self._kind)

    @staticmethod
    def validate_key(key: str) -> None:
        # Provider storage limits count bytes, while neutral references count
        # characters. Reject before I/O, preserving the neutral model contract.
        """Refuse an empty key or one over 1024 bytes."""
        if not key or len(key.encode("utf-8")) > 1024:
            from fastapi import HTTPException

            raise HTTPException(422, "Reference exceeds the hosted storage limit. Use a shorter reference.")

    def __getitem__(self, key: str) -> ModelT:
        self.validate_key(key)
        item = self._table.get_item(
            Key={"pk": self.partition(key), "sk": key},
            ConsistentRead=True,
        ).get("Item")
        if item is None:
            raise KeyError(key)
        return self._model.model_validate_json(item["document"])

    def get(self, key: str, default=None):
        """Return the record for a key, or default."""
        try:
            return self[key]
        except KeyError:
            return default

    def __setitem__(self, key: str, value: ModelT) -> None:
        self.validate_key(key)
        document = value.model_dump(mode="json")
        self._table.put_item(
            Item={
                "pk": self.partition(key),
                "sk": key,
                "document": value.model_dump_json(),
                "updated_at": document.get("updated_at", ""),
                "version": document.get("revision", document.get("version", 0)),
            }
        )

    def put_if_absent(self, key: str, value: ModelT) -> bool:
        """Write the record only if the key is new; False when it exists."""
        self.validate_key(key)
        try:
            self._table.put_item(
                Item={
                    "pk": self.partition(key), "sk": key, "document": value.model_dump_json(),
                    "version": getattr(value, "version", 0),
                },
                ConditionExpression="attribute_not_exists(pk)",
            )
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return False
            raise
        return True

    def put_if_version(
        self,
        key: str,
        value: ModelT,
        *,
        expected_version: int,
    ) -> bool:
        """Conditionally replace a versioned document without a read/write race."""

        self.validate_key(key)
        document = value.model_dump(mode="json")
        try:
            self._table.put_item(
                Item={
                    "pk": self.partition(key),
                    "sk": key,
                    "document": value.model_dump_json(),
                    "updated_at": document.get("updated_at", ""),
                    "version": document.get("revision", document.get("version", 0)),
                },
                ConditionExpression="#version = :expected",
                ExpressionAttributeNames={"#version": "version"},
                ExpressionAttributeValues={":expected": expected_version},
            )
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return False
            raise
        return True

    def __delitem__(self, key: str) -> None:
        self.validate_key(key)
        self._table.delete_item(Key={"pk": self.partition(key), "sk": key})

    def __iter__(self) -> Iterator[str]:
        for item in self._query(projection="sk"):
            yield str(item["sk"])

    def __len__(self) -> int:
        return sum(1 for _ in self._query(projection="sk"))

    def values(self):
        """Return every record in the map's partitions."""
        return [self._model.model_validate_json(item["document"]) for item in self._query()]

    def items(self):
        """Bulk materialize key/model pairs without one GetItem per record."""
        return [
            (str(item["sk"]), self._model.model_validate_json(item["document"]))
            for item in self._query()
        ]

    def _query(self, *, projection: str | None = None) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for kind in dict.fromkeys([self._kind, *self._partitions.values()]):
            kwargs: dict[str, Any] = {
                "KeyConditionExpression": Key("pk").eq(kind),
                "ConsistentRead": True,
            }
            if projection is not None:
                kwargs["ProjectionExpression"] = projection
            while True:
                response = self._table.query(**kwargs)
                items.extend(response.get("Items", []))
                last = response.get("LastEvaluatedKey")
                if not last:
                    break
                kwargs["ExclusiveStartKey"] = last
        return items


class DynamoEventMap(MutableMapping[str, list[ConsoleEvent]]):
    """Console events per job, stored in DynamoDB."""
    def __init__(self, table) -> None:
        self._table = table
        self._kind = "job-events"

    def __getitem__(self, key: str) -> list[ConsoleEvent]:
        item = self._table.get_item(
            Key={"pk": self._kind, "sk": key},
            ConsistentRead=True,
        ).get("Item")
        if item is None:
            raise KeyError(key)
        return [ConsoleEvent.model_validate(event) for event in json.loads(item["document"])]

    def get(self, key: str, default=None):
        """Return the events for a key, or default."""
        try:
            return self[key]
        except KeyError:
            return default

    def __setitem__(self, key: str, value: list[ConsoleEvent]) -> None:
        self._table.put_item(
            Item={
                "pk": self._kind,
                "sk": key,
                "document": json.dumps(
                    [event.model_dump(mode="json") for event in value],
                    separators=(",", ":"),
                ),
            }
        )

    def __delitem__(self, key: str) -> None:
        self._table.delete_item(Key={"pk": self._kind, "sk": key})

    def __iter__(self) -> Iterator[str]:
        response = self._table.query(
            KeyConditionExpression=Key("pk").eq(self._kind),
            ProjectionExpression="sk",
        )
        yield from (str(item["sk"]) for item in response.get("Items", []))

    def __len__(self) -> int:
        return sum(1 for _ in self)


def dynamo_console_state(
    *,
    table_name: str,
    region_name: str | None,
    session: boto3.Session | None = None,
) -> ConsoleState:
    """Build the durable Console state projection over one encrypted table."""

    resolved_session = session or boto3.Session(region_name=region_name)
    resource = resolved_session.resource(
        "dynamodb",
        config=sdk_config(connect_timeout=3, read_timeout=5, mode=RetryMode.ADAPTIVE, total_max_attempts=3),
    )
    table = resource.Table(table_name)
    state = ConsoleState(
        scopes=DynamoModelMap(table, kind="scopes", model=ScopeRef),
        drafts=DynamoModelMap(table, kind="control-drafts", model=ControlDraft),
        profiles=DynamoModelMap(
            table,
            kind="control-profiles",
            model=ControlProfileManifest,
        ),
        activations=DynamoModelMap(
            table,
            kind="control-activations",
            model=ControlActivation,
        ),
        control_events=DynamoModelMap(
            table,
            kind="control-events",
            model=ControlEvent,
        ),
        control_bundle_heads=DynamoModelMap(table, kind=HEAD_KIND, model=ControlBundleHead),
        gateway_policy_sets=DynamoModelMap(table, kind="gateway-policy-sets", model=GatewayPolicySet),
        release_records=DynamoModelMap(table, kind="release-records", model=ReleaseRecord),
        release_outbox=DynamoModelMap(table, kind="release-outbox", model=ReleaseEvent),
        spokes=DynamoModelMap(table, kind="spokes", model=SpokeRecord),
        systems=DynamoModelMap(table, kind="systems", model=AgenticSystemManifest),
        build_setups=DynamoModelMap(table, kind="build-setups", model=BuildSetup),
        control_configurations=DynamoModelMap(table, kind="owner-control-configurations", model=ControlConfigurationRecord),
        candidates=DynamoModelMap(table, kind="candidates", model=ReleaseCandidate),
        candidate_systems=DynamoModelMap(table, kind="candidate-snapshots", model=AgenticSystemManifest),
        governance=DynamoModelMap(table, kind="enterprise-governance", model=EnterpriseGovernance),
        nominations=DynamoModelMap(table, kind="nominations", model=CandidateNomination),
        archives=DynamoModelMap(table, kind="archives", model=ArchiveRecord),
        candidate_availability=DynamoModelMap(table, kind="candidate-availability", model=CandidateAvailability),
        governance_fences=DynamoModelMap(table, kind="governance-fences", model=GovernanceFence),
        runtime_observations=DynamoModelMap(table, kind="runtime-observations", model=RuntimeObservation),
        promotions=DynamoModelMap(table, kind="promotions", model=PromotionProjection),
        jobs=DynamoModelMap(table, kind="jobs", model=ConsoleJob),
        job_events=DynamoEventMap(table),
        overrides=DynamoModelMap(
            table,
            kind="resilience-overrides",
            model=TargetAvailabilityOverride,
        ),
        health=DynamoModelMap(table, kind="health", model=HealthProjection),
        findings=DynamoModelMap(table, kind="observer-findings", model=Finding),
        reviews=DynamoModelMap(table, kind="reviews", model=ReviewProjection),
        evidence=DynamoModelMap(table, kind="evidence", model=EvidenceProjection,
            partitions={"evidence:composition-validation:": "validation-evidence",
                        "log-masking:": "validation-evidence",  # the T-obs-2 masking receipt (an API write)
                        "control-bundle-receipt:": "validation-evidence",
                        "gateway-policies:": "validation-evidence",  # the T10.11 policy change receipt
                        "gateway-operation-receipt:": "validation-evidence",
                        "spoke-recheck:": "validation-evidence"}),  # the T10.13 operation receipt
        idempotency=DynamoModelMap(
            table,
            kind="idempotency",
            model=IdempotencyRecord,
        ),
        targets=DynamoModelMap(table, kind="targets", model=ConsoleDeploymentTarget),
        deployment_reviews=DynamoModelMap(
            table, kind="deployment-reviews", model=DeploymentReviewProjection,
        ),
        approvals=DynamoModelMap(table, kind="approvals", model=ConsoleApproval),
        worker_documents=DynamoModelMap(table, kind="worker-documents", model=WorkerDocument,
            partitions={"command:": "commands", "override-result:": "command-results", "hitl-decision:": "hitl-decisions"}),
        hookups=DynamoModelMap(table, kind="hookups", model=WorkerDocument),
        use_cases=DynamoModelMap(table, kind="use_cases", model=UseCaseRecord),
        use_case_versions=DynamoModelMap(table, kind="use-case-versions", model=UseCaseRecord),
        binding_plans=DynamoModelMap(table, kind="binding_plans", model=BindingPlan),
        use_case_deletions=DynamoModelMap(table, kind="use-case-deletions", model=UseCaseDeletion),
    )
    transaction_client = resolved_session.client("dynamodb")
    serializer = TypeSerializer()

    def persist_transaction(records):
        from aigp_console_api.work import document_version

        writes = []
        for field_name, key, value, expected_version in records:
            mapping = getattr(state, field_name)
            DynamoModelMap.validate_key(key)
            document = (
                value.model_dump_json()
                if isinstance(value, BaseModel)
                else json.dumps([event.model_dump(mode="json") for event in value])
            )
            item = {
                "pk": mapping.partition(key) if hasattr(mapping, "partition") else mapping._kind,
                "sk": key,
                "document": document,
                "version": document_version(value),
            }
            write = {
                "TableName": table_name,
                "Item": {name: serializer.serialize(raw) for name, raw in item.items()},
                "ConditionExpression": (
                    "attribute_not_exists(pk)" if expected_version is None else "#version = :expected"
                ),
            }
            if expected_version is not None:
                write["ExpressionAttributeNames"] = {"#version": "version"}
                write["ExpressionAttributeValues"] = {":expected": serializer.serialize(expected_version)}
            writes.append({"Put": write})
        try:
            transaction_client.transact_write_items(TransactItems=writes)
        except ClientError as error:
            if error.response["Error"]["Code"] == "TransactionCanceledException":
                from fastapi import HTTPException

                raise HTTPException(409, "Concurrent command changed. Retry with the same idempotency key.") from error
            raise

    state.persist_transaction = persist_transaction
    return state
