"""DynamoDB-backed atomic multi-window budget ledger."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.parse import quote

from agentic_harness.governance.finops.contracts.models import (
    SHARED_BUDGET_SCOPES,
    AgentCoreAttribution,
    BudgetSnapshot,
    BudgetWindowRef,
    CostReservation,
    ReservationRequest,
    ReservationStatus,
    UsageEvent,
)
from agentic_harness.governance.finops.reservations.service import BudgetContention
from agentic_harness.governance.finops.retention import PERSISTENT_STORAGE_RETENTION_VERSION


class DynamoDBBudgetLedger:
    """Use optimistic transactions so concurrent callers cannot overspend a window."""

    def __init__(
        self,
        table_name: str,
        *,
        region_name: str | None = None,
        resource=None,
        transaction_client=None,
        max_attempts: int = 5,
        shared_table_name: str | None = None,
    ) -> None:
        if not table_name:
            raise ValueError("table_name is required")
        if shared_table_name == table_name:
            raise ValueError("the shared ledger must be a distinct table")
        if resource is None:
            import boto3

            resource = boto3.resource("dynamodb", region_name=region_name)
            transaction_client = transaction_client or boto3.client(
                "dynamodb",
                region_name=region_name,
            )
        self._table_name = table_name
        self._table = resource.Table(table_name)
        # Account and LoB counters total across every client on one shared table.
        self._shared_table_name = shared_table_name
        self._shared_table = resource.Table(shared_table_name) if shared_table_name else None
        self._client = transaction_client or resource.meta.client
        self._serialize_transactions = transaction_client is not None
        self._max_attempts = max_attempts

    @staticmethod
    def _segment(value: str | None) -> str:
        return quote(value or "_", safe="-_.~")

    @classmethod
    def _counter_key(
        cls,
        reservation: ReservationRequest | CostReservation,
        window: BudgetWindowRef,
    ) -> dict[str, str]:
        allocation = reservation.allocation
        shared = window.scope.value in SHARED_BUDGET_SCOPES
        namespace = "#".join(
            (
                cls._segment(None if shared else allocation.application),
                cls._segment(allocation.environment),
                cls._segment(window.scope.value),
                cls._segment(None if shared else allocation.tenant_ref),
                cls._segment(window.subject_ref or reservation.subject_ref),
            )
        )
        return {"pk": f"budget#v2#{namespace}", "sk": f"window#{window.key}"}

    def _counter_table_name(self, window: BudgetWindowRef) -> str:
        if self._shared_table_name and window.scope.value in SHARED_BUDGET_SCOPES:
            return self._shared_table_name
        return self._table_name

    @staticmethod
    def _legacy_counter_key(subject_ref: str, window_key: str) -> dict[str, str]:
        return {"pk": f"budget#{subject_ref}", "sk": f"window#{window_key}"}

    @classmethod
    def _reservation_key(
        cls,
        reservation: ReservationRequest | CostReservation,
    ) -> dict[str, str]:
        allocation = reservation.allocation
        scopes = ",".join(sorted({window.scope.value for window in reservation.windows})) or "_"
        namespace = "#".join(
            (
                cls._segment(allocation.application),
                cls._segment(allocation.environment),
                cls._segment(scopes),
                cls._segment(allocation.tenant_ref),
                cls._segment(reservation.subject_ref),
            )
        )
        return {
            "pk": f"reservation#v2#{namespace}#{reservation.reservation_id}",
            "sk": "reservation",
        }

    @staticmethod
    def _unnamespaced_v2_reservation_key(reservation_id: str) -> dict[str, str]:
        return {"pk": f"reservation#v2#{reservation_id}", "sk": "reservation"}

    @staticmethod
    def _v1_reservation_key(reservation_id: str) -> dict[str, str]:
        return {"pk": f"reservation#{reservation_id}", "sk": "reservation"}

    @staticmethod
    def _runtime_digest(resource_arn: str) -> str:
        return hashlib.sha256(resource_arn.encode("utf-8")).hexdigest()

    def _transaction_items(self, transaction: list[dict]) -> list[dict]:
        """Serialize only for the dedicated low-level transaction client."""

        if not self._serialize_transactions:
            return transaction
        from boto3.dynamodb.types import TypeSerializer

        serializer = TypeSerializer()
        serialized = []
        for action in transaction:
            operation, request = next(iter(action.items()))
            normalized = dict(request)
            for field in ("Key", "Item", "ExpressionAttributeValues"):
                if field in normalized:
                    normalized[field] = {
                        key: serializer.serialize(value) for key, value in normalized[field].items()
                    }
            serialized.append({operation: normalized})
        return serialized

    @staticmethod
    def _raise_for_non_retryable_transaction(error: Exception, operation: str) -> None:
        """Surface malformed transactions instead of misreporting them as contention."""

        response = getattr(error, "response", {})
        reasons = response.get("CancellationReasons", ()) if isinstance(response, dict) else ()
        failures = [
            reason
            for reason in reasons
            if isinstance(reason, dict)
            and reason.get("Code")
            not in {None, "None", "ConditionalCheckFailed", "TransactionConflict"}
        ]
        if not failures:
            message = (
                response.get("Error", {}).get("Message", "") if isinstance(response, dict) else ""
            )
            if "ValidationError" in message:
                raise RuntimeError(
                    f"DynamoDB {operation} transaction rejected: {message}"
                ) from error
            return
        summary = "; ".join(
            f"{reason.get('Code', 'Unknown')}: {reason.get('Message', 'no detail')}"
            for reason in failures
        )
        raise RuntimeError(f"DynamoDB {operation} transaction rejected: {summary}") from error

    @classmethod
    def _runtime_inventory_key(cls, resource_arn: str) -> dict[str, str]:
        return {
            "pk": f"runtime-inventory#v2#{cls._runtime_digest(resource_arn)}",
            "sk": "runtime",
        }

    @classmethod
    def _legacy_runtime_inventory_key(cls, resource_arn: str) -> dict[str, str]:
        return {
            "pk": f"runtime-inventory#v1#{cls._runtime_digest(resource_arn)}",
            "sk": "runtime",
        }

    @classmethod
    def _runtime_session_key(
        cls,
        resource_arn: str,
        session_id: str,
    ) -> dict[str, str]:
        return {
            "pk": f"runtime-session#v3#{cls._runtime_digest(resource_arn)}",
            "sk": f"session#{session_id}",
        }

    @staticmethod
    def _usage_outbox_key(event_id: str) -> dict[str, str]:
        digest = hashlib.sha256(event_id.encode("utf-8")).hexdigest()
        return {"pk": f"usage-outbox#v1#{digest}", "sk": "event"}

    @classmethod
    def _usage_outbox_item(
        cls,
        event: UsageEvent,
        *,
        created_at: datetime | None = None,
        settlement_ref: str | None = None,
    ) -> dict[str, object]:
        current = created_at or datetime.now(UTC)
        item: dict[str, object] = {
            **cls._usage_outbox_key(event.event_id),
            "entity_type": "usage-outbox",
            "schema_version": 1,
            "storage_retention_version": PERSISTENT_STORAGE_RETENTION_VERSION,
            "event_id": event.event_id,
            "event_json": event.model_dump_json(),
            "status": "pending",
            "gsi2pk": "usage-outbox#pending",
            "gsi2sk": f"{current.isoformat()}#{event.event_id}",
            "created_at": current.isoformat(),
        }
        if settlement_ref is not None:
            item["settlement_ref"] = settlement_ref
        return item

    def _existing_usage_event(
        self,
        event: UsageEvent,
        *,
        settlement_ref: str | None = None,
    ) -> dict | None:
        item = self._table.get_item(
            Key=self._usage_outbox_key(event.event_id),
            ConsistentRead=True,
        ).get("Item")
        if item is not None and item.get("event_json") != event.model_dump_json():
            raise ValueError(f"usage event id collision: {event.event_id}")
        if item is not None and item.get("settlement_ref") != settlement_ref:
            raise ValueError(f"usage event settlement collision: {event.event_id}")
        return item

    def enqueue_usage(self, event: UsageEvent) -> bool:
        """Durably enqueue one unreserved usage fact by stable ``event_id``."""

        item = self._usage_outbox_item(event)
        try:
            self._table.put_item(
                Item=item,
                ConditionExpression="attribute_not_exists(pk)",
            )
        except self._client.exceptions.ConditionalCheckFailedException:
            self._existing_usage_event(event)
            return False
        return True

    @classmethod
    def _v2_runtime_session_key(
        cls,
        resource_arn: str,
        session_id: str,
    ) -> dict[str, str]:
        return {
            "pk": f"runtime-session#v2#{cls._runtime_digest(resource_arn)}",
            "sk": f"session#{session_id}",
        }

    @classmethod
    def _legacy_runtime_session_key(
        cls,
        resource_arn: str,
        session_id: str,
    ) -> dict[str, str]:
        return {
            "pk": f"runtime-session#v1#{cls._runtime_digest(resource_arn)}",
            "sk": f"session#{session_id}",
        }

    def _read_counter(
        self,
        reservation: ReservationRequest | CostReservation,
        window: BudgetWindowRef,
    ) -> dict:
        key = self._counter_key(reservation, window)
        shared = self._counter_table_name(window) != self._table_name
        table = self._shared_table if shared else self._table
        item = table.get_item(
            Key=key,
            ConsistentRead=True,
        ).get("Item")
        if item is None and not shared:  # v1 rows never existed on the shared table
            legacy_key = self._legacy_counter_key(
                window.subject_ref or reservation.subject_ref,
                window.key,
            )
            legacy = self._table.get_item(
                Key=legacy_key,
                ConsistentRead=True,
            ).get("Item")
            if legacy is not None:
                item = {
                    **legacy,
                    **key,
                    "schema_version": 2,
                    "migrated_from": "v1",
                }
        return item or {
            **key,
            "limit": window.limit,
            "reserved": Decimal("0"),
            "spent": Decimal("0"),
            "version": 0,
            "schema_version": 2,
        }

    def reserve(
        self,
        request: ReservationRequest,
        *,
        enforce_limits: bool = True,
    ) -> CostReservation | None:
        if len(request.windows) > 99:
            raise ValueError("one DynamoDB reservation supports at most 99 counters")
        reservation = CostReservation(
            reservation_id=request.reservation_id,
            subject_ref=request.subject_ref,
            amount=request.amount,
            currency=request.currency,
            windows=request.windows,
            scope_refs=request.scope_refs,
            allocation=request.allocation,
            estimate=request.estimate,
        )
        created_at = datetime.now(UTC)
        for _attempt in range(self._max_attempts):
            counters = [self._read_counter(request, window) for window in request.windows]
            if enforce_limits and any(
                window.enforced
                and Decimal(str(counter.get("spent", 0)))
                + Decimal(str(counter.get("reserved", 0)))
                + request.amount
                > window.limit
                for counter, window in zip(counters, request.windows, strict=True)
            ):
                return None
            transaction = []
            for counter, window in zip(counters, request.windows, strict=True):
                old_version = int(counter.get("version", 0))
                transaction.append(
                    {
                        "Update": {
                            "TableName": self._counter_table_name(window),
                            "Key": self._counter_key(request, window),
                            "UpdateExpression": (
                                "SET #limit = :limit, #reserved = :reserved, "
                                "#spent = :spent, #version = :next, #updated_at = :now"
                            ),
                            "ConditionExpression": (
                                "attribute_not_exists(#version) OR #version = :old"
                            ),
                            "ExpressionAttributeNames": {
                                "#limit": "limit",
                                "#reserved": "reserved",
                                "#spent": "spent",
                                "#version": "version",
                                "#updated_at": "updated_at",
                                "#schema_version": "schema_version",
                            },
                            "ExpressionAttributeValues": {
                                ":limit": window.limit,
                                ":reserved": Decimal(str(counter.get("reserved", 0)))
                                + request.amount,
                                ":spent": Decimal(str(counter.get("spent", 0))),
                                ":old": old_version,
                                ":next": old_version + 1,
                                ":now": datetime.now(UTC).isoformat(),
                                ":schema_version": 2,
                            },
                        }
                    }
                )
                transaction[-1]["Update"]["UpdateExpression"] += (
                    ", #schema_version = :schema_version"
                )
            reservation_item = {
                **self._reservation_key(request),
                "subject_ref": request.subject_ref,
                "amount": request.amount,
                "currency": request.currency,
                "status": ReservationStatus.RESERVED.value,
                "windows": [
                    {
                        "window": window.window.value,
                        "scope": window.scope.value,
                        "subject_ref": window.subject_ref,
                        "key": window.key,
                        "limit": window.limit,
                    }
                    for window in request.windows
                ],
                "reservation_json": reservation.model_dump_json(),
                "schema_version": 2,
                "storage_retention_version": PERSISTENT_STORAGE_RETENTION_VERSION,
                "created_at": created_at.isoformat(),
            }
            if request.expires_at is not None:
                expires_epoch = int(request.expires_at.timestamp())
                reservation_item.update(
                    {
                        "entity_type": "gateway-finops-reservation",
                        "expires_at_epoch": expires_epoch,
                        "gsi1pk": "gateway-reservation#pending",
                        "gsi1sk": f"{expires_epoch:020d}#{request.reservation_id}",
                    }
                )
            if request.correlation_ref is not None:
                reservation_item["correlation_ref"] = request.correlation_ref
            for key in ("session_id", "trace_id"):  # join keys, only when the caller sent them
                if getattr(request, key) is not None:
                    reservation_item[key] = getattr(request, key)
            transaction.append(
                {
                    "Put": {
                        "TableName": self._table_name,
                        "Item": reservation_item,
                        "ConditionExpression": "attribute_not_exists(pk)",
                    }
                }
            )
            try:
                self._client.transact_write_items(
                    TransactItems=self._transaction_items(transaction)
                )
            except self._client.exceptions.TransactionCanceledException as exc:
                self._raise_for_non_retryable_transaction(exc, "budget reservation")
                existing = self._table.get_item(
                    Key=self._reservation_key(request),
                    ConsistentRead=True,
                ).get("Item")
                if existing is not None:
                    stored = CostReservation.model_validate_json(
                        existing["reservation_json"]
                    )
                    if (
                        stored.subject_ref != reservation.subject_ref
                        or stored.amount != reservation.amount
                        or stored.currency != reservation.currency
                        or stored.windows != reservation.windows
                        or stored.allocation != reservation.allocation
                        or stored.estimate != reservation.estimate
                    ):
                        raise ValueError(
                            "reservation id was reused with different request data"
                        ) from exc
                    return stored
                continue
            return reservation
        raise BudgetContention("budget reservation contention exceeded retry limit")

    def _transition(
        self,
        reservation: CostReservation,
        *,
        status: ReservationStatus,
        actual_amount: Decimal,
        correlation_key: dict[str, str] | None = None,
        correlation_status: str | None = None,
        usage_event: UsageEvent | None = None,
    ) -> CostReservation:
        key = self._reservation_key(reservation)
        stored = self._table.get_item(Key=key, ConsistentRead=True).get("Item")
        if stored is None:
            for compatibility_key in (
                self._unnamespaced_v2_reservation_key(reservation.reservation_id),
                self._v1_reservation_key(reservation.reservation_id),
            ):
                stored = self._table.get_item(
                    Key=compatibility_key,
                    ConsistentRead=True,
                ).get("Item")
                if stored is not None:
                    key = compatibility_key
                    break
        if stored is None:
            raise KeyError(f"unknown reservation {reservation.reservation_id}")
        current_status = ReservationStatus(stored["status"])
        if current_status is ReservationStatus.RELEASED:
            return reservation.model_copy(update={"status": current_status})
        if (
            current_status is ReservationStatus.COMMITTED
            and status is not ReservationStatus.COMMITTED
        ):
            return reservation.model_copy(update={"status": current_status})
        for _attempt in range(self._max_attempts):
            counters = [self._read_counter(reservation, window) for window in reservation.windows]
            transaction = []
            for counter, window in zip(counters, reservation.windows, strict=True):
                old_version = int(counter.get("version", 0))
                reserved = Decimal(str(counter.get("reserved", 0)))
                spent = Decimal(str(counter.get("spent", 0)))
                if current_status is ReservationStatus.RESERVED:
                    reserved = max(Decimal("0"), reserved - reservation.amount)
                    if status is ReservationStatus.COMMITTED:
                        spent += actual_amount
                elif status is ReservationStatus.COMMITTED:
                    previous_actual = Decimal(str(stored.get("actual_amount", 0)))
                    spent = max(
                        Decimal("0"),
                        spent + actual_amount - previous_actual,
                    )
                transaction.append(
                    {
                        "Update": {
                            "TableName": self._counter_table_name(window),
                            "Key": self._counter_key(reservation, window),
                            "UpdateExpression": (
                                "SET #reserved = :reserved, #spent = :spent, "
                                "#version = :next, #updated_at = :now"
                            ),
                            "ConditionExpression": "#version = :old",
                            "ExpressionAttributeNames": {
                                "#reserved": "reserved",
                                "#spent": "spent",
                                "#version": "version",
                                "#updated_at": "updated_at",
                            },
                            "ExpressionAttributeValues": {
                                ":reserved": reserved,
                                ":spent": spent,
                                ":old": old_version,
                                ":next": old_version + 1,
                                ":now": datetime.now(UTC).isoformat(),
                            },
                        }
                    }
                )
            transaction.append(
                {
                    "Update": {
                        "TableName": self._table_name,
                        "Key": key,
                        "UpdateExpression": (
                            "SET #status = :next, actual_amount = :actual "
                            "REMOVE gsi1pk, gsi1sk"
                        ),
                        "ConditionExpression": "#status = :current_status",
                        "ExpressionAttributeNames": {"#status": "status"},
                        "ExpressionAttributeValues": {
                            ":next": status.value,
                            ":actual": actual_amount,
                            ":current_status": current_status.value,
                        },
                    }
                }
            )
            if correlation_key is not None and correlation_status is not None:
                transaction.append(
                    {
                        "Update": {
                            "TableName": self._table_name,
                            "Key": correlation_key,
                            "UpdateExpression": (
                                "SET #status = :next, actual_amount = :actual, "
                                "gsi1pk = :gsi_status, updated_at = :now"
                            ),
                            "ConditionExpression": "#status = :pending",
                            "ExpressionAttributeNames": {"#status": "status"},
                            "ExpressionAttributeValues": {
                                ":next": correlation_status,
                                ":actual": actual_amount,
                                ":gsi_status": f"runtime-timeout#{correlation_status}",
                                ":now": datetime.now(UTC).isoformat(),
                                ":pending": "pending",
                            },
                        }
                    }
                )
            if usage_event is not None:
                transaction.append(
                    {
                        "Put": {
                            "TableName": self._table_name,
                            "Item": self._usage_outbox_item(
                                usage_event,
                                settlement_ref=reservation.reservation_id,
                            ),
                            "ConditionExpression": "attribute_not_exists(pk)",
                        }
                    }
                )
            if len(transaction) > 100:
                raise ValueError("budget settlement exceeds DynamoDB's 100-action limit")
            try:
                self._client.transact_write_items(
                    TransactItems=self._transaction_items(transaction)
                )
            except self._client.exceptions.TransactionCanceledException as exc:
                self._raise_for_non_retryable_transaction(exc, "budget reconciliation")
                if (
                    usage_event is not None
                    and self._existing_usage_event(
                        usage_event,
                        settlement_ref=reservation.reservation_id,
                    )
                    is not None
                ):
                    _stored_key, current = self._stored_reservation(reservation)
                    if (
                        ReservationStatus(current["status"]) is ReservationStatus.COMMITTED
                        and Decimal(str(current.get("actual_amount", 0))) == actual_amount
                    ):
                        return reservation.model_copy(
                            update={"status": ReservationStatus.COMMITTED}
                        )
                    raise RuntimeError("usage outbox exists without its atomic budget settlement")
                continue
            return reservation.model_copy(update={"status": status})
        raise RuntimeError("budget reconciliation contention exceeded retry limit")

    def commit(
        self,
        reservation: CostReservation,
        actual_amount: Decimal | str,
    ) -> CostReservation:
        actual = Decimal(str(actual_amount))
        if actual < 0 or not actual.is_finite():
            raise ValueError("actual amount must be finite and non-negative")
        return self._transition(
            reservation,
            status=ReservationStatus.COMMITTED,
            actual_amount=actual,
        )

    def commit_with_usage(
        self,
        reservation: CostReservation,
        actual_amount: Decimal | str,
        event: UsageEvent,
    ) -> CostReservation:
        """Atomically settle a reservation and enqueue its immutable usage fact."""

        actual = Decimal(str(actual_amount))
        if actual < 0 or not actual.is_finite():
            raise ValueError("actual amount must be finite and non-negative")
        if len(reservation.windows) > 98:
            raise ValueError("atomic budget settlement with usage supports at most 98 counters")
        return self._transition(
            reservation,
            status=ReservationStatus.COMMITTED,
            actual_amount=actual,
            usage_event=event,
        )

    def release(self, reservation: CostReservation) -> CostReservation:
        return self.release_many((reservation,))[0]

    def _stored_reservation(
        self,
        reservation: CostReservation,
    ) -> tuple[dict[str, str], dict]:
        key = self._reservation_key(reservation)
        stored = self._table.get_item(Key=key, ConsistentRead=True).get("Item")
        if stored is None:
            for compatibility_key in (
                self._unnamespaced_v2_reservation_key(reservation.reservation_id),
                self._v1_reservation_key(reservation.reservation_id),
            ):
                stored = self._table.get_item(
                    Key=compatibility_key,
                    ConsistentRead=True,
                ).get("Item")
                if stored is not None:
                    key = compatibility_key
                    break
        if stored is None:
            raise KeyError(f"unknown reservation {reservation.reservation_id}")
        return key, stored

    def release_many(
        self,
        reservations: tuple[CostReservation, ...],
    ) -> tuple[CostReservation, ...]:
        """Release related reserves in one optimistic DynamoDB transaction."""

        unique = {reservation.reservation_id: reservation for reservation in reservations}
        for _attempt in range(self._max_attempts):
            stored = {
                reservation_id: self._stored_reservation(reservation)
                for reservation_id, reservation in unique.items()
            }
            active = {
                reservation_id: (unique[reservation_id], key, item)
                for reservation_id, (key, item) in stored.items()
                if ReservationStatus(item["status"]) is ReservationStatus.RESERVED
            }
            if not active:
                return tuple(
                    reservation.model_copy(
                        update={
                            "status": ReservationStatus(
                                stored[reservation.reservation_id][1]["status"]
                            )
                        }
                    )
                    for reservation in reservations
                )

            counters: dict[tuple[str, str, str], dict] = {}
            for reservation, _key, _item in active.values():
                for window in reservation.windows:
                    counter_key = self._counter_key(reservation, window)
                    table_name = self._counter_table_name(window)
                    identity = (table_name, counter_key["pk"], counter_key["sk"])
                    entry = counters.setdefault(
                        identity,
                        {
                            "table": table_name,
                            "key": counter_key,
                            "counter": self._read_counter(reservation, window),
                            "amount": Decimal("0"),
                        },
                    )
                    entry["amount"] += reservation.amount
            if len(counters) + len(active) > 100:
                raise ValueError("one atomic DynamoDB release supports at most 100 actions")

            transaction = []
            now = datetime.now(UTC).isoformat()
            for entry in counters.values():
                counter = entry["counter"]
                old_version = int(counter.get("version", 0))
                transaction.append(
                    {
                        "Update": {
                            "TableName": entry["table"],
                            "Key": entry["key"],
                            "UpdateExpression": (
                                "SET #reserved = :reserved, #version = :next, #updated_at = :now"
                            ),
                            "ConditionExpression": (
                                "attribute_not_exists(#version) OR #version = :old"
                            ),
                            "ExpressionAttributeNames": {
                                "#reserved": "reserved",
                                "#version": "version",
                                "#updated_at": "updated_at",
                            },
                            "ExpressionAttributeValues": {
                                ":reserved": max(
                                    Decimal("0"),
                                    Decimal(str(counter.get("reserved", 0))) - entry["amount"],
                                ),
                                ":old": old_version,
                                ":next": old_version + 1,
                                ":now": now,
                            },
                        }
                    }
                )
            for _reservation, key, _item in active.values():
                transaction.append(
                    {
                        "Update": {
                            "TableName": self._table_name,
                            "Key": key,
                            "UpdateExpression": (
                                "SET #status = :released REMOVE gsi1pk, gsi1sk"
                            ),
                            "ConditionExpression": "#status = :reserved",
                            "ExpressionAttributeNames": {"#status": "status"},
                            "ExpressionAttributeValues": {
                                ":released": ReservationStatus.RELEASED.value,
                                ":reserved": ReservationStatus.RESERVED.value,
                            },
                        }
                    }
                )
            try:
                self._client.transact_write_items(
                    TransactItems=self._transaction_items(transaction)
                )
            except self._client.exceptions.TransactionCanceledException as exc:
                self._raise_for_non_retryable_transaction(exc, "budget release")
                continue
            released_ids = set(active)
            return tuple(
                reservation.model_copy(
                    update={
                        "status": (
                            ReservationStatus.RELEASED
                            if reservation.reservation_id in released_ids
                            else ReservationStatus(stored[reservation.reservation_id][1]["status"])
                        )
                    }
                )
                for reservation in reservations
            )
        raise RuntimeError("atomic budget release contention exceeded retry limit")

    def expired_gateway_reservations(
        self,
        *,
        limit: int = 100,
    ) -> tuple[CostReservation, ...]:
        """Load expired pending Gateway reserves, including correlation-write orphans."""

        if limit <= 0:
            raise ValueError("limit must be positive")
        now = int(datetime.now(UTC).timestamp())
        response = self._table.query(
            IndexName="runtime-timeout",
            KeyConditionExpression="gsi1pk = :pending AND gsi1sk <= :now",
            ExpressionAttributeValues={
                ":pending": "gateway-reservation#pending",
                ":now": f"{now:020d}#~",
            },
            Limit=limit,
        )
        return tuple(
            CostReservation.model_validate_json(item["reservation_json"])
            for item in response.get("Items", ())
            if str(item.get("status")) == ReservationStatus.RESERVED.value
        )

    def snapshots(self, reservation: CostReservation) -> tuple[BudgetSnapshot, ...]:
        result = []
        for window in reservation.windows:
            subject_ref = window.subject_ref or reservation.subject_ref
            counter = self._read_counter(reservation, window)
            result.append(
                BudgetSnapshot(
                    scope=window.scope,
                    subject_ref=subject_ref,
                    window_key=window.key,
                    limit=Decimal(str(counter.get("limit", window.limit))),
                    reserved=Decimal(str(counter.get("reserved", 0))),
                    spent=Decimal(str(counter.get("spent", 0))),
                )
            )
        return tuple(result)

    def bind_runtime_session(
        self,
        reservation: CostReservation,
        *,
        resource_arn: str,
        session_id: str,
        timeout: timedelta,
    ) -> None:
        if not resource_arn or not session_id:
            raise ValueError("Runtime correlation requires resource ARN and session ID")
        if timeout <= timedelta(0):
            raise ValueError("Runtime correlation timeout must be positive")
        key = self._runtime_session_key(resource_arn, session_id)
        now = datetime.now(UTC)
        item = {
            **key,
            "entity_type": "runtime-session",
            "schema_version": 3,
            "resource_arn": resource_arn,
            "session_id": session_id,
            "reservation_ids": [reservation.reservation_id],
            "reservation_jsons": [reservation.model_dump_json()],
            "active_reservation_ids": {reservation.reservation_id},
            "timeout_seconds": int(timeout.total_seconds()),
            "observed_amount": Decimal("0"),
            "status": "active",
            "storage_retention_version": PERSISTENT_STORAGE_RETENTION_VERSION,
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
        }
        try:
            self._table.put_item(
                Item=item,
                ConditionExpression="attribute_not_exists(pk)",
            )
        except self._client.exceptions.ConditionalCheckFailedException:
            for _attempt in range(self._max_attempts):
                existing = self._table.get_item(
                    Key=key,
                    ConsistentRead=True,
                ).get("Item")
                if not existing:
                    raise
                reservation_ids = list(existing.get("reservation_ids") or ())
                if reservation.reservation_id in reservation_ids:
                    return
                expected_active = set(existing.get("active_reservation_ids") or ())
                active = {*expected_active, reservation.reservation_id}
                active_condition = (
                    "active_reservation_ids = :expected_active"
                    if expected_active
                    else "attribute_not_exists(active_reservation_ids)"
                )
                values: dict[str, object] = {
                    ":ids": [reservation.reservation_id],
                    ":jsons": [reservation.model_dump_json()],
                    ":active_ids": active,
                    ":active": "active",
                    ":timeout": max(
                        int(existing.get("timeout_seconds", 0)),
                        int(timeout.total_seconds()),
                    ),
                    ":now": now.isoformat(),
                    ":reservation_id": reservation.reservation_id,
                    ":expected_ids": reservation_ids,
                }
                if expected_active:
                    values[":expected_active"] = expected_active
                try:
                    self._table.update_item(
                        Key=key,
                        UpdateExpression=(
                            "SET reservation_ids = list_append(reservation_ids, :ids), "
                            "reservation_jsons = list_append(reservation_jsons, :jsons), "
                            "active_reservation_ids = :active_ids, #status = :active, "
                            "timeout_seconds = :timeout, updated_at = :now "
                            "REMOVE expires_at, expires_at_epoch, gsi1pk, gsi1sk"
                        ),
                        ConditionExpression=(
                            "reservation_ids = :expected_ids AND "
                            f"{active_condition} AND "
                            "NOT contains(reservation_ids, :reservation_id)"
                        ),
                        ExpressionAttributeNames={"#status": "status"},
                        ExpressionAttributeValues=values,
                    )
                except self._client.exceptions.ConditionalCheckFailedException:
                    continue
                return
            raise RuntimeError("Runtime interaction binding contention exceeded retry limit")

    def complete_runtime_session_interaction(
        self,
        reservation: CostReservation,
        *,
        resource_arn: str,
        session_id: str,
        completed_at: datetime,
    ) -> None:
        if completed_at.tzinfo is None:
            raise ValueError("Runtime interaction completion must be timezone-aware")
        key = self._runtime_session_key(resource_arn, session_id)
        for _attempt in range(self._max_attempts):
            item = self._table.get_item(Key=key, ConsistentRead=True).get("Item")
            if item is None or reservation.reservation_id not in set(
                item.get("reservation_ids") or ()
            ):
                raise KeyError("unknown Runtime interaction correlation")
            expected_active = set(item.get("active_reservation_ids") or ())
            if reservation.reservation_id not in expected_active:
                return
            active = expected_active - {reservation.reservation_id}
            try:
                if active:
                    self._table.update_item(
                        Key=key,
                        UpdateExpression=(
                            "SET active_reservation_ids = :active_ids, updated_at = :now"
                        ),
                        ConditionExpression=("active_reservation_ids = :expected_active"),
                        ExpressionAttributeValues={
                            ":active_ids": active,
                            ":expected_active": expected_active,
                            ":now": completed_at.isoformat(),
                        },
                    )
                    return
                timeout_seconds = int(item["timeout_seconds"])
                expires_at = completed_at + timedelta(seconds=timeout_seconds)
                expires_epoch = int(expires_at.timestamp())
                self._table.update_item(
                    Key=key,
                    UpdateExpression=(
                        "SET #status = :pending, expires_at = :expires_at, "
                        "expires_at_epoch = :expires_epoch, gsi1pk = :gsi, "
                        "gsi1sk = :gsi_sk, updated_at = :now "
                        "REMOVE active_reservation_ids"
                    ),
                    ConditionExpression=("active_reservation_ids = :expected_active"),
                    ExpressionAttributeNames={"#status": "status"},
                    ExpressionAttributeValues={
                        ":pending": "pending",
                        ":expires_at": expires_at.isoformat(),
                        ":expires_epoch": expires_epoch,
                        ":gsi": "runtime-timeout#pending",
                        ":gsi_sk": (
                            f"{expires_epoch:020d}#"
                            f"{self._runtime_digest(resource_arn)}#{session_id}"
                        ),
                        ":expected_active": expected_active,
                        ":now": completed_at.isoformat(),
                    },
                )
            except self._client.exceptions.ConditionalCheckFailedException:
                continue
            return
        raise RuntimeError("Runtime interaction completion contention exceeded retry limit")

    def _runtime_correlation(
        self,
        resource_arn: str,
        session_id: str,
    ) -> tuple[dict[str, str], dict] | None:
        key = self._runtime_session_key(resource_arn, session_id)
        item = self._table.get_item(Key=key, ConsistentRead=True).get("Item")
        if item is None:
            for compatibility_key in (
                self._v2_runtime_session_key(resource_arn, session_id),
                self._legacy_runtime_session_key(resource_arn, session_id),
            ):
                item = self._table.get_item(
                    Key=compatibility_key,
                    ConsistentRead=True,
                ).get("Item")
                if item is not None:
                    key = compatibility_key
                    break
        if item is None:
            return None
        return key, item

    def reconcile_runtime_session(
        self,
        *,
        resource_arn: str,
        session_id: str,
        actual_amount: Decimal,
        observed_at: datetime,
        observation_ref: str | None = None,
        usage_event: UsageEvent | None = None,
    ) -> CostReservation | None:
        actual = Decimal(str(actual_amount))
        if actual < 0 or not actual.is_finite():
            raise ValueError("actual amount must be finite and non-negative")
        if observed_at.tzinfo is None:
            raise ValueError("Runtime usage observation must be timezone-aware")
        for _attempt in range(self._max_attempts):
            correlation = self._runtime_correlation(resource_arn, session_id)
            if correlation is None:
                return None
            key, item = correlation
            if int(item.get("schema_version", 1)) < 3:
                reservation = CostReservation.model_validate_json(item["reservation_json"])
                return self._transition(
                    reservation,
                    status=ReservationStatus.COMMITTED,
                    actual_amount=actual,
                    correlation_key=key,
                    correlation_status="reconciled",
                )
            old_observed = Decimal(str(item.get("observed_amount", 0)))
            observed = old_observed + actual
            active = set(item.get("active_reservation_ids") or ())
            update = (
                "SET observed_amount = :observed, updated_at = :now"
                if active
                else (
                    "SET observed_amount = :observed, #status = :pending, "
                    "expires_at = :expires_at, expires_at_epoch = :expires_epoch, "
                    "gsi1pk = :gsi, gsi1sk = :gsi_sk, updated_at = :now"
                )
            )
            values: dict[str, object] = {
                ":observed": observed,
                ":old_observed": old_observed,
                ":now": observed_at.isoformat(),
            }
            condition = "observed_amount = :old_observed"
            names = None
            if active:
                values[":expected_active"] = active
                condition += " AND active_reservation_ids = :expected_active"
            else:
                condition += " AND attribute_not_exists(active_reservation_ids)"
                expires_at = observed_at + timedelta(seconds=int(item["timeout_seconds"]))
                expires_epoch = int(expires_at.timestamp())
                values.update(
                    {
                        ":pending": "pending",
                        ":expires_at": expires_at.isoformat(),
                        ":expires_epoch": expires_epoch,
                        ":gsi": "runtime-timeout#pending",
                        ":gsi_sk": (
                            f"{expires_epoch:020d}#{self._runtime_digest(resource_arn)}"
                            f"#{session_id}"
                        ),
                    }
                )
                names = {"#status": "status"}
            request = {
                "Key": key,
                "UpdateExpression": update,
                "ConditionExpression": condition,
                "ExpressionAttributeValues": values,
            }
            if names:
                request["ExpressionAttributeNames"] = names
            try:
                if observation_ref:
                    marker_key = {
                        "pk": key["pk"],
                        "sk": (
                            "usage#" + hashlib.sha256(observation_ref.encode("utf-8")).hexdigest()
                        ),
                    }
                    transaction = [
                        {
                            "Put": {
                                "TableName": self._table_name,
                                "Item": {
                                    **marker_key,
                                    "entity_type": "runtime-usage-record",
                                    "schema_version": 3,
                                    "observation_ref": observation_ref,
                                    "actual_amount": actual,
                                    "storage_retention_version": PERSISTENT_STORAGE_RETENTION_VERSION,
                                },
                                "ConditionExpression": "attribute_not_exists(pk)",
                            }
                        },
                        {
                            "Update": {
                                "TableName": self._table_name,
                                **request,
                            }
                        },
                    ]
                    if usage_event is not None:
                        transaction.append(
                            {
                                "Put": {
                                    "TableName": self._table_name,
                                    "Item": self._usage_outbox_item(
                                        usage_event,
                                        created_at=observed_at,
                                    ),
                                    "ConditionExpression": "attribute_not_exists(pk)",
                                }
                            }
                        )
                    self._client.transact_write_items(
                        TransactItems=self._transaction_items(transaction)
                    )
                else:
                    if usage_event is not None:
                        raise ValueError("durable Runtime usage requires an observation reference")
                    self._table.update_item(**request)
            except self._client.exceptions.ConditionalCheckFailedException:
                continue
            except self._client.exceptions.TransactionCanceledException as exc:
                self._raise_for_non_retryable_transaction(exc, "runtime usage")
                marker = self._table.get_item(
                    Key=marker_key,
                    ConsistentRead=True,
                ).get("Item")
                if marker is not None:
                    if usage_event is not None and self._existing_usage_event(usage_event) is None:
                        self.enqueue_usage(usage_event)
                    return None
                continue
            reservation = CostReservation.model_validate_json(item["reservation_jsons"][0])
            if not active and str(item.get("status")) in {"timed-out", "reconciled"}:
                settled = self._settle_runtime_correlation(
                    key,
                    authoritative=True,
                )
                return settled[0] if settled else reservation
            return reservation
        raise RuntimeError("Runtime usage accumulation contention exceeded retry limit")

    def runtime_reservation(
        self,
        *,
        resource_arn: str,
        session_id: str,
    ) -> CostReservation | None:
        correlation = self._runtime_correlation(resource_arn, session_id)
        if correlation is None:
            return None
        item = correlation[1]
        value = (
            item["reservation_jsons"][0]
            if int(item.get("schema_version", 1)) >= 3
            else item["reservation_json"]
        )
        return CostReservation.model_validate_json(value)

    def _settle_runtime_correlation(
        self,
        key: dict[str, str],
        *,
        authoritative: bool | None,
        expired_before: datetime | None = None,
    ) -> tuple[CostReservation, ...]:
        cutoff = int(expired_before.timestamp()) if expired_before is not None else None
        for _attempt in range(self._max_attempts):
            item = self._table.get_item(Key=key, ConsistentRead=True).get("Item")
            if item is None or int(item.get("schema_version", 1)) < 3:
                return ()
            if item.get("active_reservation_ids") or str(item.get("status")) != "pending":
                return ()
            if cutoff is not None and int(item.get("expires_at_epoch", cutoff + 1)) > cutoff:
                return ()
            reservations = tuple(
                CostReservation.model_validate_json(value) for value in item["reservation_jsons"]
            )
            observed = Decimal(str(item.get("observed_amount", 0)))
            use_authoritative = authoritative if authoritative is not None else observed > 0
            total_reserved = sum(
                (reservation.amount for reservation in reservations),
                Decimal("0"),
            )
            remaining = observed
            committed = []
            for index, reservation in enumerate(reservations):
                if not use_authoritative or observed == 0:
                    actual = reservation.amount
                elif index == len(reservations) - 1:
                    actual = remaining
                else:
                    actual = observed * reservation.amount / total_reserved
                    remaining -= actual
                committed.append(
                    self._transition(
                        reservation,
                        status=ReservationStatus.COMMITTED,
                        actual_amount=actual,
                    )
                )
            condition = (
                "#status = :pending AND observed_amount = :observed "
                "AND attribute_not_exists(active_reservation_ids)"
            )
            values: dict[str, object] = {
                ":status": "reconciled" if use_authoritative else "timed-out",
                ":actual": observed if use_authoritative else total_reserved,
                ":now": datetime.now(UTC).isoformat(),
                ":pending": "pending",
                ":observed": observed,
            }
            if cutoff is not None:
                condition += " AND expires_at_epoch <= :cutoff"
                values[":cutoff"] = cutoff
            try:
                self._table.update_item(
                    Key=key,
                    UpdateExpression=(
                        "SET #status = :status, actual_amount = :actual, updated_at = :now "
                        "REMOVE expires_at, expires_at_epoch, gsi1pk, gsi1sk"
                    ),
                    ConditionExpression=condition,
                    ExpressionAttributeNames={"#status": "status"},
                    ExpressionAttributeValues=values,
                )
            except self._client.exceptions.ConditionalCheckFailedException:
                continue
            return tuple(committed)
        raise RuntimeError("Runtime session settlement contention exceeded retry limit")

    def finalize_expired_runtime_sessions(
        self,
        *,
        now: datetime,
        limit: int = 100,
    ) -> tuple[CostReservation, ...]:
        if limit < 1:
            raise ValueError("limit must be positive")
        cutoff = f"{int(now.timestamp()):020d}#~"
        response = self._table.query(
            IndexName="runtime-timeout-index",
            KeyConditionExpression="gsi1pk = :pending AND gsi1sk <= :cutoff",
            ExpressionAttributeValues={
                ":pending": "runtime-timeout#pending",
                ":cutoff": cutoff,
            },
            Limit=limit,
            ConsistentRead=False,
        )
        committed = []
        for item in response.get("Items", ()):
            key = {"pk": item["pk"], "sk": item["sk"]}
            if int(item.get("schema_version", 1)) >= 3:
                if item.get("active_reservation_ids"):
                    continue
                committed.extend(
                    self._settle_runtime_correlation(
                        key,
                        authoritative=None,
                        expired_before=now,
                    )
                )
                continue
            reservation = CostReservation.model_validate_json(item["reservation_json"])
            committed.append(
                self._transition(
                    reservation,
                    status=ReservationStatus.COMMITTED,
                    actual_amount=reservation.amount,
                    correlation_key=key,
                    correlation_status="timed-out",
                )
            )
        return tuple(committed)

    def put_runtime_inventory(
        self,
        attribution: AgentCoreAttribution,
        *,
        rates: Mapping[str, Decimal] | None = None,
        rate_card_version: str | None = None,
    ) -> None:
        if not attribution.runtime_arn:
            raise ValueError("Runtime inventory requires a resource ARN")
        self._table.put_item(
            Item={
                **self._runtime_inventory_key(attribution.runtime_arn),
                "entity_type": "runtime-inventory",
                "schema_version": 2,
                "resource_arn": attribution.runtime_arn,
                "attribution_json": attribution.model_dump_json(),
                "rates": {key: Decimal(str(value)) for key, value in (rates or {}).items()},
                "rate_card_version": rate_card_version or "unknown",
                "updated_at": datetime.now(UTC).isoformat(),
            }
        )

    def runtime_inventory(self, resource_arn: str) -> AgentCoreAttribution | None:
        item = self._table.get_item(
            Key=self._runtime_inventory_key(resource_arn),
            ConsistentRead=True,
        ).get("Item")
        if item is None:
            item = self._table.get_item(
                Key=self._legacy_runtime_inventory_key(resource_arn),
                ConsistentRead=True,
            ).get("Item")
        if item is None:
            return None
        return AgentCoreAttribution.model_validate_json(item["attribution_json"])
