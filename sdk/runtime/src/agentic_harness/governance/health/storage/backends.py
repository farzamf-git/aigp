"""In-memory and DynamoDB stores for latest health evidence."""

from __future__ import annotations

import json
from decimal import Decimal
from threading import RLock
from time import time

from agentic_harness.governance.health.contracts.models import (
    ComponentRef,
    HealthScope,
    HealthSignal,
)


class InMemoryHealthStore:
    def __init__(self) -> None:
        self._lock = RLock()
        self._signals: dict[tuple[str, str, str, str], HealthSignal] = {}
        self._components: dict[str, ComponentRef] = {}

    def put(self, signal: HealthSignal) -> None:
        key = (
            signal.component.scope.key,
            signal.component.logical_key,
            signal.facet.value,
            signal.source,
        )
        with self._lock:
            previous = self._signals.get(key)
            if previous is None or signal.observed_at >= previous.observed_at:
                self._signals[key] = signal
                self._components[signal.component.key] = signal.component

    def signals(self, component: ComponentRef) -> list[HealthSignal]:
        with self._lock:
            return [
                signal
                for (scope_key, component_key, _facet, _source), signal in self._signals.items()
                if scope_key == component.scope.key and component_key == component.logical_key
            ]

    def components(self, scope: HealthScope) -> list[ComponentRef]:
        with self._lock:
            return sorted(
                (component for component in self._components.values() if component.scope == scope),
                key=lambda item: item.logical_key,
            )


class DynamoDBHealthStore:
    """Store one current signal per component/facet/source with DynamoDB TTL."""

    def __init__(
        self,
        table_name: str,
        *,
        region_name: str | None = None,
        resource=None,
    ) -> None:
        if not table_name:
            raise ValueError("table_name is required")
        if resource is None:
            import boto3
            from botocore.config import Config

            resource = boto3.resource(
                "dynamodb",
                region_name=region_name,
                config=Config(
                    retries={"mode": "adaptive", "total_max_attempts": 3},
                    connect_timeout=3,
                    read_timeout=5,
                ),
            )
        self._table = resource.Table(table_name)

    @staticmethod
    def _item(signal: HealthSignal) -> dict:
        # DynamoDB rejects Python floats. JSON round-tripping converts every
        # nested numeric value to Decimal without coupling the domain model to
        # boto3's wire representation.
        component = json.loads(
            signal.component.model_dump_json(),
            parse_float=Decimal,
        )
        serialized = json.loads(signal.model_dump_json(), parse_float=Decimal)
        return {
            "scope_key": signal.component.scope.key,
            "record_key": (
                f"{signal.component.storage_prefix}{signal.facet.value}#{signal.source}"
            ),
            "component": component,
            "signal": serialized,
            "observed_at": signal.observed_at.isoformat(),
            "expires_epoch": int(signal.expires_at.timestamp()),
        }

    def put(self, signal: HealthSignal) -> None:
        from botocore.exceptions import ClientError

        item = self._item(signal)
        try:
            self._table.put_item(
                Item=item,
                ConditionExpression=(
                    "attribute_not_exists(observed_at) OR observed_at <= :observed_at"
                ),
                ExpressionAttributeValues={":observed_at": item["observed_at"]},
            )
        except ClientError as exc:
            error = exc.response.get("Error", {})
            if error.get("Code") == "ConditionalCheckFailedException":
                return
            raise

    def signals(self, component: ComponentRef) -> list[HealthSignal]:
        items: list[dict] = []
        kwargs = {
            "KeyConditionExpression": (
                "scope_key = :scope AND begins_with(record_key, :component)"
            ),
            "FilterExpression": "expires_epoch > :now",
            "ExpressionAttributeValues": {
                ":scope": component.scope.key,
                ":component": component.storage_prefix,
                ":now": int(time()),
            },
            "ConsistentRead": False,
        }
        while True:
            response = self._table.query(**kwargs)
            items.extend(response.get("Items", []))
            last = response.get("LastEvaluatedKey")
            if not last:
                break
            kwargs["ExclusiveStartKey"] = last
        return [HealthSignal.model_validate(item["signal"]) for item in items if item.get("signal")]

    def components(self, scope: HealthScope) -> list[ComponentRef]:
        items: list[dict] = []
        kwargs = {
            "KeyConditionExpression": "scope_key = :scope",
            "FilterExpression": "expires_epoch > :now",
            "ExpressionAttributeValues": {
                ":scope": scope.key,
                ":now": int(time()),
            },
            "ProjectionExpression": "record_key, component, expires_epoch",
            "ConsistentRead": False,
        }
        while True:
            response = self._table.query(**kwargs)
            items.extend(response.get("Items", []))
            last = response.get("LastEvaluatedKey")
            if not last:
                break
            kwargs["ExclusiveStartKey"] = last
        components = {
            ComponentRef.model_validate(item["component"]).key: ComponentRef.model_validate(
                item["component"]
            )
            for item in items
            if item.get("component") and item.get("record_key")
        }
        return sorted(components.values(), key=lambda item: item.logical_key)
