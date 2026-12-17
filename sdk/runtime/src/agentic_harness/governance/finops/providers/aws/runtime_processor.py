"""Dependency-light Lambda processor for AgentCore Runtime ``USAGE_LOGS``.

The deployment packager places this module at the root of a Lambda zip, so it
intentionally depends only on the Python standard library and the boto3 runtime
included by AWS Lambda. Reusable contracts remain in ``agentic_harness.governance.finops``; this is
the concrete AWS delivery adapter.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import quote


def _digest(resource_arn: str) -> str:
    return hashlib.sha256(resource_arn.encode("utf-8")).hexdigest()


def _inventory_key(resource_arn: str) -> dict[str, str]:
    return {
        "pk": f"runtime-inventory#v2#{_digest(resource_arn)}",
        "sk": "runtime",
    }


def _session_key(resource_arn: str, session_id: str) -> dict[str, str]:
    return {
        "pk": f"runtime-session#v3#{_digest(resource_arn)}",
        "sk": f"session#{session_id}",
    }


def _v2_session_key(resource_arn: str, session_id: str) -> dict[str, str]:
    return {
        "pk": f"runtime-session#v2#{_digest(resource_arn)}",
        "sk": f"session#{session_id}",
    }


def _legacy_key(prefix: str, resource_arn: str, sk: str) -> dict[str, str]:
    return {
        "pk": f"{prefix}#v1#{_digest(resource_arn)}",
        "sk": sk,
    }


def _segment(value: str | None) -> str:
    return quote(value or "_", safe="-_.~")


def _counter_key(reservation: dict[str, Any], window: dict[str, Any]) -> dict[str, str]:
    allocation = reservation["allocation"]
    namespace = "#".join(
        (
            _segment(allocation["application"]),
            _segment(allocation["environment"]),
            _segment(window["scope"]),
            _segment(allocation.get("tenant_ref")),
            _segment(window.get("subject_ref") or reservation["subject_ref"]),
        )
    )
    return {"pk": f"budget#v2#{namespace}", "sk": f"window#{window['key']}"}


def _reservation_key(reservation: dict[str, Any]) -> dict[str, str]:
    allocation = reservation["allocation"]
    scopes = ",".join(sorted({str(window["scope"]) for window in reservation["windows"]})) or "_"
    namespace = "#".join(
        (
            _segment(allocation["application"]),
            _segment(allocation["environment"]),
            _segment(scopes),
            _segment(allocation.get("tenant_ref")),
            _segment(reservation["subject_ref"]),
        )
    )
    return {
        "pk": (f"reservation#v2#{namespace}#{reservation['reservation_id']}"),
        "sk": "reservation",
    }


def _json_default(value: Any) -> str:
    if isinstance(value, Decimal):
        return format(value, "f")
    raise TypeError(f"unsupported JSON value: {type(value).__name__}")


def _usage_outbox_key(event_id: str) -> dict[str, str]:
    digest = hashlib.sha256(event_id.encode("utf-8")).hexdigest()
    return {"pk": f"usage-outbox#v1#{digest}", "sk": "event"}


def _usage_outbox_item(
    event: dict[str, Any],
    *,
    created_at: datetime | None = None,
    settlement_ref: str | None = None,
) -> dict[str, Any]:
    current = created_at or datetime.now(UTC)
    item = {
        **_usage_outbox_key(str(event["event_id"])),
        "entity_type": "usage-outbox",
        "schema_version": 1,
        "storage_retention_version": 1,
        "event_id": str(event["event_id"]),
        "event_json": json.dumps(
            event,
            default=_json_default,
            separators=(",", ":"),
        ),
        "status": "pending",
        "gsi2pk": "usage-outbox#pending",
        "gsi2sk": f"{current.isoformat()}#{event['event_id']}",
        "created_at": current.isoformat(),
    }
    if settlement_ref is not None:
        item["settlement_ref"] = settlement_ref
    return item


def _existing_usage_event(
    table,
    event: dict[str, Any],
    *,
    settlement_ref: str | None = None,
) -> dict[str, Any] | None:
    existing = table.get_item(
        Key=_usage_outbox_key(str(event["event_id"])),
        ConsistentRead=True,
    ).get("Item")
    if existing is None:
        return None
    expected = _usage_outbox_item(
        event,
        settlement_ref=settlement_ref,
    )
    if existing.get("event_json") != expected["event_json"]:
        raise ValueError(f"usage event id collision: {event['event_id']}")
    if existing.get("settlement_ref") != settlement_ref:
        raise ValueError(f"usage event settlement collision: {event['event_id']}")
    return existing


def _enqueue_usage(
    table,
    event: dict[str, Any],
    *,
    settlement_ref: str | None = None,
) -> bool:
    try:
        table.put_item(
            Item=_usage_outbox_item(event, settlement_ref=settlement_ref),
            ConditionExpression="attribute_not_exists(pk)",
        )
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        _existing_usage_event(
            table,
            event,
            settlement_ref=settlement_ref,
        )
        return False
    return True


def _decode_record(encoded: str) -> dict[str, Any]:
    raw = base64.b64decode(encoded)
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Runtime usage record must be a JSON object")
    body = value.get("body")
    if isinstance(body, str):
        try:
            parsed = json.loads(body)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            value = {**value, **parsed}
    elif isinstance(body, dict):
        value = {**value, **body}
    resource = value.get("resource")
    if isinstance(resource, dict):
        resource_attributes = resource.get("attributes")
        if isinstance(resource_attributes, dict):
            value = {**resource_attributes, **value}
    attributes = value.get("attributes")
    if isinstance(attributes, dict):
        value = {**attributes, **value}
    return value


def _hours(
    record: dict[str, Any],
    official_hours_key: str,
    seconds_key: str,
    legacy_hours_key: str,
) -> Decimal:
    if official_hours_key in record:
        value = Decimal(str(record[official_hours_key]))
    elif seconds_key in record:
        value = Decimal(str(record[seconds_key])) / Decimal("3600")
    else:
        value = Decimal(str(record.get(legacy_hours_key, 0) or 0))
    if not value.is_finite() or value < 0:
        raise ValueError(f"{official_hours_key} must be a finite non-negative number")
    return value


def _actual_amount(record: dict[str, Any], inventory: dict[str, Any]) -> Decimal:
    rates = inventory.get("rates") or {}
    vcpu = _hours(
        record,
        "agent.runtime.vcpu.hours.used",
        "agent.runtime.vcpu.seconds.used",
        "vcpu.hours",
    )
    memory = _hours(
        record,
        "agent.runtime.memory.gb_hours.used",
        "agent.runtime.memory.gb_seconds.used",
        "memory.gb_hours",
    )
    if "runtime_vcpu_hours" not in rates or "runtime_memory_gb_hours" not in rates:
        raise ValueError("Runtime inventory has no exact active-compute rates")
    return vcpu * Decimal(str(rates["runtime_vcpu_hours"])) + memory * Decimal(
        str(rates["runtime_memory_gb_hours"])
    )


def _read_counter(table, reservation: dict[str, Any], window: dict[str, Any]) -> dict:
    key = _counter_key(reservation, window)
    item = table.get_item(Key=key, ConsistentRead=True).get("Item")
    if item is not None:
        return item
    legacy = table.get_item(
        Key={
            "pk": f"budget#{window.get('subject_ref') or reservation['subject_ref']}",
            "sk": f"window#{window['key']}",
        },
        ConsistentRead=True,
    ).get("Item")
    return {
        **(legacy or {}),
        **key,
        "limit": Decimal(str((legacy or {}).get("limit", window["limit"]))),
        "reserved": Decimal(str((legacy or {}).get("reserved", 0))),
        "spent": Decimal(str((legacy or {}).get("spent", 0))),
        "version": int((legacy or {}).get("version", 0)),
        "schema_version": 2,
    }


def _transition(
    table,
    *,
    correlation: dict[str, Any],
    actual_amount: Decimal,
    correlation_status: str,
    usage_event: dict[str, Any],
) -> dict[str, Any] | None:
    reservation = json.loads(correlation["reservation_json"])
    reservation_id = reservation["reservation_id"]
    reservation_key = _reservation_key(reservation)
    stored = table.get_item(Key=reservation_key, ConsistentRead=True).get("Item")
    if stored is None:
        for compatibility_key in (
            {
                "pk": f"reservation#v2#{reservation_id}",
                "sk": "reservation",
            },
            {
                "pk": f"reservation#{reservation_id}",
                "sk": "reservation",
            },
        ):
            stored = table.get_item(
                Key=compatibility_key,
                ConsistentRead=True,
            ).get("Item")
            if stored is not None:
                reservation_key = compatibility_key
                break
    if stored is None:
        return None
    if stored.get("status") != "reserved":
        if (
            stored.get("status") == "committed"
            and Decimal(str(stored.get("actual_amount", 0))) == actual_amount
            and _existing_usage_event(
                table,
                usage_event,
                settlement_ref=reservation_id,
            )
            is not None
        ):
            return reservation
        return None

    counters = [_read_counter(table, reservation, window) for window in reservation["windows"]]
    transaction: list[dict[str, Any]] = []
    reserved_amount = Decimal(str(reservation["amount"]))
    for counter, window in zip(counters, reservation["windows"], strict=True):
        old_version = int(counter.get("version", 0))
        transaction.append(
            {
                "Update": {
                    "TableName": table.name,
                    "Key": _counter_key(reservation, window),
                    "UpdateExpression": (
                        "SET #reserved = :reserved, #spent = :spent, "
                        "#version = :next, #updated_at = :now, "
                        "#schema_version = :schema"
                    ),
                    "ConditionExpression": ("attribute_not_exists(#version) OR #version = :old"),
                    "ExpressionAttributeNames": {
                        "#reserved": "reserved",
                        "#spent": "spent",
                        "#version": "version",
                        "#updated_at": "updated_at",
                        "#schema_version": "schema_version",
                    },
                    "ExpressionAttributeValues": {
                        ":reserved": max(
                            Decimal("0"),
                            Decimal(str(counter.get("reserved", 0))) - reserved_amount,
                        ),
                        ":spent": Decimal(str(counter.get("spent", 0))) + actual_amount,
                        ":old": old_version,
                        ":next": old_version + 1,
                        ":now": datetime.now(UTC).isoformat(),
                        ":schema": 2,
                    },
                }
            }
        )
    transaction.extend(
        (
            {
                "Update": {
                    "TableName": table.name,
                    "Key": reservation_key,
                    "UpdateExpression": "SET #status = :committed, actual_amount = :actual",
                    "ConditionExpression": "#status = :reserved",
                    "ExpressionAttributeNames": {"#status": "status"},
                    "ExpressionAttributeValues": {
                        ":committed": "committed",
                        ":actual": actual_amount,
                        ":reserved": "reserved",
                    },
                }
            },
            {
                "Update": {
                    "TableName": table.name,
                    "Key": {"pk": correlation["pk"], "sk": correlation["sk"]},
                    "UpdateExpression": (
                        "SET #status = :next, actual_amount = :actual, "
                        "gsi1pk = :gsi, updated_at = :now"
                    ),
                    "ConditionExpression": "#status = :pending",
                    "ExpressionAttributeNames": {"#status": "status"},
                    "ExpressionAttributeValues": {
                        ":next": correlation_status,
                        ":actual": actual_amount,
                        ":gsi": f"runtime-timeout#{correlation_status}",
                        ":now": datetime.now(UTC).isoformat(),
                        ":pending": "pending",
                    },
                }
            },
        )
    )
    transaction.append(
        {
            "Put": {
                "TableName": table.name,
                "Item": _usage_outbox_item(
                    usage_event,
                    settlement_ref=reservation_id,
                ),
                "ConditionExpression": "attribute_not_exists(pk)",
            }
        }
    )
    if len(transaction) > 100:
        raise ValueError("Runtime settlement exceeds DynamoDB's 100-action limit")
    table.meta.client.transact_write_items(TransactItems=transaction)
    return reservation


def _stored_reservation(
    table,
    reservation: dict[str, Any],
) -> tuple[dict[str, str], dict[str, Any]] | None:
    reservation_id = reservation["reservation_id"]
    keys = (
        _reservation_key(reservation),
        {"pk": f"reservation#v2#{reservation_id}", "sk": "reservation"},
        {"pk": f"reservation#{reservation_id}", "sk": "reservation"},
    )
    for key in keys:
        stored = table.get_item(Key=key, ConsistentRead=True).get("Item")
        if stored is not None:
            return key, stored
    return None


def _settle_reservation(
    table,
    reservation: dict[str, Any],
    actual_amount: Decimal,
    *,
    usage_event: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Commit or correct one reservation while preserving counter atomicity."""

    for _attempt in range(5):
        resolved = _stored_reservation(table, reservation)
        if resolved is None:
            return None
        reservation_key, stored = resolved
        status = str(stored.get("status", ""))
        if status == "released":
            return None
        if status not in {"reserved", "committed"}:
            return None
        if (
            usage_event is not None
            and status == "committed"
            and Decimal(str(stored.get("actual_amount", 0))) == actual_amount
            and _existing_usage_event(
                table,
                usage_event,
                settlement_ref=str(reservation["reservation_id"]),
            )
            is not None
        ):
            return reservation
        counters = [_read_counter(table, reservation, window) for window in reservation["windows"]]
        transaction: list[dict[str, Any]] = []
        reserved_amount = Decimal(str(reservation["amount"]))
        previous_actual = Decimal(str(stored.get("actual_amount", 0)))
        for counter, window in zip(
            counters,
            reservation["windows"],
            strict=True,
        ):
            old_version = int(counter.get("version", 0))
            reserved = Decimal(str(counter.get("reserved", 0)))
            spent = Decimal(str(counter.get("spent", 0)))
            if status == "reserved":
                reserved = max(Decimal("0"), reserved - reserved_amount)
                spent += actual_amount
            else:
                spent = max(
                    Decimal("0"),
                    spent + actual_amount - previous_actual,
                )
            transaction.append(
                {
                    "Update": {
                        "TableName": table.name,
                        "Key": _counter_key(reservation, window),
                        "UpdateExpression": (
                            "SET #reserved = :reserved, #spent = :spent, "
                            "#version = :next, #updated_at = :now, "
                            "#schema_version = :schema"
                        ),
                        "ConditionExpression": (
                            "attribute_not_exists(#version) OR #version = :old"
                        ),
                        "ExpressionAttributeNames": {
                            "#reserved": "reserved",
                            "#spent": "spent",
                            "#version": "version",
                            "#updated_at": "updated_at",
                            "#schema_version": "schema_version",
                        },
                        "ExpressionAttributeValues": {
                            ":reserved": reserved,
                            ":spent": spent,
                            ":old": old_version,
                            ":next": old_version + 1,
                            ":now": datetime.now(UTC).isoformat(),
                            ":schema": 2,
                        },
                    }
                }
            )
        transaction.append(
            {
                "Update": {
                    "TableName": table.name,
                    "Key": reservation_key,
                    "UpdateExpression": ("SET #status = :committed, actual_amount = :actual"),
                    "ConditionExpression": "#status = :current",
                    "ExpressionAttributeNames": {"#status": "status"},
                    "ExpressionAttributeValues": {
                        ":committed": "committed",
                        ":actual": actual_amount,
                        ":current": status,
                    },
                }
            }
        )
        if usage_event is not None:
            transaction.append(
                {
                    "Put": {
                        "TableName": table.name,
                        "Item": _usage_outbox_item(
                            usage_event,
                            settlement_ref=str(reservation["reservation_id"]),
                        ),
                        "ConditionExpression": "attribute_not_exists(pk)",
                    }
                }
            )
        if len(transaction) > 100:
            raise ValueError("Runtime reservation settlement exceeds DynamoDB's 100-action limit")
        try:
            table.meta.client.transact_write_items(TransactItems=transaction)
        except table.meta.client.exceptions.TransactionCanceledException:
            if (
                usage_event is not None
                and _existing_usage_event(
                    table,
                    usage_event,
                    settlement_ref=str(reservation["reservation_id"]),
                )
                is not None
            ):
                resolved_after = _stored_reservation(table, reservation)
                if resolved_after is not None:
                    _key, stored_after = resolved_after
                    if (
                        stored_after.get("status") == "committed"
                        and Decimal(str(stored_after.get("actual_amount", 0))) == actual_amount
                    ):
                        return reservation
                raise RuntimeError(
                    "Runtime usage outbox exists without its atomic budget settlement"
                )
            continue
        return reservation
    raise RuntimeError("Runtime reservation settlement contention exceeded retry limit")


def _reservation_jsons(correlation: dict[str, Any]) -> tuple[str, ...]:
    values = correlation.get("reservation_jsons")
    if values:
        return tuple(str(value) for value in values)
    value = correlation.get("reservation_json")
    return (str(value),) if value else ()


def _desired_settlements(
    correlation: dict[str, Any],
    *,
    authoritative: bool,
) -> tuple[tuple[dict[str, Any], Decimal], ...]:
    """Split aggregate Runtime actuals proportionally across interactions."""

    reservations = tuple(json.loads(value) for value in _reservation_jsons(correlation))
    if not reservations:
        return ()
    observed = Decimal(str(correlation.get("observed_amount", 0)))
    total_reserved = sum(
        (Decimal(str(reservation["amount"])) for reservation in reservations),
        Decimal("0"),
    )
    remaining = observed
    result = []
    for index, reservation in enumerate(reservations):
        if not authoritative or observed == 0:
            amount = Decimal(str(reservation["amount"]))
        elif index == len(reservations) - 1:
            amount = remaining
        else:
            amount = observed * Decimal(str(reservation["amount"])) / total_reserved
            remaining -= amount
        result.append((reservation, amount))
    return tuple(result)


def _timeout_usage_event(
    reservation: dict[str, Any],
    correlation: dict[str, Any],
    amount: Decimal,
    *,
    occurred_at: datetime,
    telemetry_source: str,
) -> dict[str, Any]:
    return {
        "event_id": f"runtime-timeout:{reservation['reservation_id']}",
        "occurred_at": occurred_at.isoformat(),
        "kind": "runtime",
        "service": "agentcore-runtime",
        "operation": "active-compute",
        "resource_ref": correlation["resource_arn"],
        "invocation_ref": correlation["session_id"],
        "quantities": {},
        "estimate": {
            **reservation["estimate"],
            "amount": amount,
        },
        "allocation": reservation["allocation"],
        "outcome": "estimated-timeout",
        "attributes": {"telemetry_source": telemetry_source},
    }


def _correlation_expiry(
    correlation: dict[str, Any],
    *,
    fallback: datetime,
) -> datetime:
    """Return the stable expiry instant used to identify timeout evidence."""

    value = correlation.get("expires_at")
    if value:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            pass
        else:
            return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    epoch = correlation.get("expires_at_epoch")
    if epoch is not None:
        return datetime.fromtimestamp(int(epoch), tz=UTC)
    return fallback


def _settle_session(
    table,
    correlation: dict[str, Any],
    *,
    authoritative: bool | None,
    expired_before: datetime | None = None,
    max_attempts: int = 5,
) -> tuple[dict[str, Any], ...]:
    """Conditionally settle one stable correlation snapshot.

    Every attempt re-reads the base-table item consistently. Reservation
    corrections may complete before the final correlation transition, but that
    transition is conditional on the exact observed amount, pending state,
    inactivity, and optional timeout cutoff. A concurrent late record therefore
    invalidates the attempt; the next attempt corrects already-committed
    reservations to the new aggregate before retrying the state transition.
    """

    key = {"pk": correlation["pk"], "sk": correlation["sk"]}
    cutoff = int(expired_before.timestamp()) if expired_before is not None else None
    for _attempt in range(max_attempts):
        current = table.get_item(Key=key, ConsistentRead=True).get("Item")
        if current is None or int(current.get("schema_version", 1)) < 3:
            return ()
        status = str(current.get("status"))
        if current.get("active_reservation_ids") or status not in {
            "pending",
            "settling-timeout",
        }:
            return ()
        if status == "settling-timeout" and authoritative is True:
            return ()
        if cutoff is not None and int(current.get("expires_at_epoch", cutoff + 1)) > cutoff:
            return ()

        observed = Decimal(str(current.get("observed_amount", 0)))
        use_authoritative = (
            False
            if status == "settling-timeout"
            else (authoritative if authoritative is not None else observed > 0)
        )
        if not use_authoritative and status == "pending":
            claim_values: dict[str, object] = {
                ":settling": "settling-timeout",
                ":pending": "pending",
                ":observed": observed,
                ":now": datetime.now(UTC).isoformat(),
            }
            claim_condition = (
                "#status = :pending AND observed_amount = :observed "
                "AND attribute_not_exists(active_reservation_ids)"
            )
            if cutoff is not None:
                claim_condition += " AND expires_at_epoch <= :cutoff"
                claim_values[":cutoff"] = cutoff
            try:
                table.meta.client.transact_write_items(
                    TransactItems=[
                        {
                            "Update": {
                                "TableName": table.name,
                                "Key": key,
                                "UpdateExpression": ("SET #status = :settling, updated_at = :now"),
                                "ConditionExpression": claim_condition,
                                "ExpressionAttributeNames": {"#status": "status"},
                                "ExpressionAttributeValues": claim_values,
                            }
                        }
                    ]
                )
            except table.meta.client.exceptions.TransactionCanceledException:
                continue
            current["status"] = "settling-timeout"
            status = "settling-timeout"
        settled = []
        for reservation, amount in _desired_settlements(
            current,
            authoritative=use_authoritative,
        ):
            usage_event = (
                None
                if use_authoritative
                else _timeout_usage_event(
                    reservation,
                    current,
                    amount,
                    occurred_at=_correlation_expiry(
                        current,
                        fallback=expired_before or datetime.now(UTC),
                    ),
                    telemetry_source="inactive-runtime-usage-timeout",
                )
            )
            if (
                _settle_reservation(
                    table,
                    reservation,
                    amount,
                    usage_event=usage_event,
                )
                is not None
            ):
                settled.append(reservation)
        total = (
            observed
            if use_authoritative
            else sum(
                (Decimal(str(item["amount"])) for item in settled),
                Decimal("0"),
            )
        )
        condition = (
            "#status = :current_status AND observed_amount = :observed "
            "AND attribute_not_exists(active_reservation_ids)"
        )
        values: dict[str, object] = {
            ":status": "reconciled" if use_authoritative else "timed-out",
            ":actual": total,
            ":now": datetime.now(UTC).isoformat(),
            ":current_status": status,
            ":observed": observed,
        }
        if cutoff is not None:
            condition += " AND expires_at_epoch <= :cutoff"
            values[":cutoff"] = cutoff
        transaction = [
            {
                "Update": {
                    "TableName": table.name,
                    "Key": key,
                    "UpdateExpression": (
                        "SET #status = :status, actual_amount = :actual, updated_at = :now "
                        "REMOVE expires_at, expires_at_epoch, gsi1pk, gsi1sk"
                    ),
                    "ConditionExpression": condition,
                    "ExpressionAttributeNames": {"#status": "status"},
                    "ExpressionAttributeValues": values,
                }
            }
        ]
        try:
            table.meta.client.transact_write_items(TransactItems=transaction)
        except table.meta.client.exceptions.TransactionCanceledException:
            continue
        correlation.clear()
        correlation.update(
            {
                **current,
                "status": values[":status"],
                "actual_amount": total,
                "updated_at": values[":now"],
            }
        )
        return tuple(settled)
    raise RuntimeError("Runtime session settlement contention exceeded retry limit")


def _usage_record_key(
    correlation: dict[str, Any],
    record: dict[str, Any],
    actual_amount: Decimal,
) -> dict[str, str]:
    digest = _usage_record_digest(record, actual_amount)
    return {"pk": correlation["pk"], "sk": f"usage#{digest}"}


def _usage_record_digest(
    record: dict[str, Any],
    actual_amount: Decimal,
) -> str:
    identity = json.dumps(
        {
            "timestamp": record.get("event_timestamp"),
            "actual_amount": format(actual_amount, "f"),
            "vcpu": record.get("agent.runtime.vcpu.hours.used")
            or record.get("agent.runtime.vcpu.seconds.used"),
            "memory": record.get("agent.runtime.memory.gb_hours.used")
            or record.get("agent.runtime.memory.gb_seconds.used"),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _accumulate_usage(
    table,
    correlation: dict[str, Any],
    record: dict[str, Any],
    actual_amount: Decimal,
    usage_event: dict[str, Any],
) -> bool:
    """Atomically add one provider record and its durable usage envelope."""

    now = datetime.now(UTC)
    marker = {
        **_usage_record_key(correlation, record, actual_amount),
        "entity_type": "runtime-usage-record",
        "schema_version": 3,
        "actual_amount": actual_amount,
        "event_timestamp": str(record.get("event_timestamp") or ""),
        # This standalone adapter cannot import the installed SDK. Version 1
        # matches its persistent accounting contract; usage replay stays fenced.
        "storage_retention_version": 1,
    }
    key = {"pk": correlation["pk"], "sk": correlation["sk"]}
    for attempt in range(5):
        current = (
            correlation
            if attempt == 0
            else table.get_item(Key=key, ConsistentRead=True).get("Item")
        )
        if current is None:
            raise RuntimeError("Runtime session correlation disappeared during accumulation")
        current_status = str(current.get("status") or "")
        if current_status == "settling-timeout":
            raise RuntimeError("Runtime timeout settlement is in progress")
        active = bool(current.get("active_reservation_ids"))
        update_expression = "SET updated_at = :now"
        values: dict[str, object] = {
            ":delta": actual_amount,
            ":now": now.isoformat(),
            ":current_status": current_status,
        }
        names = {"#status": "status"}
        if active:
            values[":active_reservation_id"] = next(iter(current["active_reservation_ids"]))
            condition = (
                "contains(active_reservation_ids, :active_reservation_id) "
                "AND #status = :current_status"
            )
        else:
            condition = "attribute_not_exists(active_reservation_ids) AND #status = :current_status"
            timeout_seconds = int(
                current.get("timeout_seconds")
                or os.environ.get("FINOPS_RUNTIME_USAGE_TIMEOUT_SECONDS", "900")
            )
            expires_epoch = int(now.timestamp()) + timeout_seconds
            update_expression += (
                ", #status = :pending, expires_at = :expires_at, "
                "expires_at_epoch = :expires_epoch, gsi1pk = :gsi, gsi1sk = :gsi_sk"
            )
            values.update(
                {
                    ":pending": "pending",
                    ":expires_at": datetime.fromtimestamp(
                        expires_epoch,
                        tz=UTC,
                    ).isoformat(),
                    ":expires_epoch": expires_epoch,
                    ":gsi": "runtime-timeout#pending",
                    ":gsi_sk": (
                        f"{expires_epoch:020d}#{_digest(str(current['resource_arn']))}"
                        f"#{current['session_id']}"
                    ),
                }
            )
        update_expression += " ADD observed_amount :delta"
        update = {
            "TableName": table.name,
            "Key": key,
            "UpdateExpression": update_expression,
            "ConditionExpression": condition,
            "ExpressionAttributeValues": values,
        }
        if names:
            update["ExpressionAttributeNames"] = names
        transaction = [
            {
                "Put": {
                    "TableName": table.name,
                    "Item": marker,
                    "ConditionExpression": "attribute_not_exists(pk)",
                }
            },
            {"Update": update},
            {
                "Put": {
                    "TableName": table.name,
                    "Item": _usage_outbox_item(
                        usage_event,
                        created_at=now,
                        settlement_ref=f"{key['pk']}:{key['sk']}",
                    ),
                    "ConditionExpression": "attribute_not_exists(pk)",
                }
            },
        ]
        try:
            table.meta.client.transact_write_items(TransactItems=transaction)
        except table.meta.client.exceptions.TransactionCanceledException:
            existing = table.get_item(
                Key={"pk": marker["pk"], "sk": marker["sk"]},
                ConsistentRead=True,
            ).get("Item")
            if existing is not None:
                if (
                    _existing_usage_event(
                        table,
                        usage_event,
                        settlement_ref=f"{key['pk']}:{key['sk']}",
                    )
                    is None
                ):
                    _enqueue_usage(
                        table,
                        usage_event,
                        settlement_ref=f"{key['pk']}:{key['sk']}",
                    )
                return False
            continue
        correlation["observed_amount"] = (
            Decimal(str(current.get("observed_amount", 0))) + actual_amount
        )
        correlation["updated_at"] = now.isoformat()
        if not active:
            correlation.update(
                {
                    "status": "pending",
                    "expires_at": values[":expires_at"],
                    "expires_at_epoch": values[":expires_epoch"],
                    "gsi1pk": values[":gsi"],
                    "gsi1sk": values[":gsi_sk"],
                }
            )
        return True
    raise RuntimeError("Runtime usage accumulation contention exceeded retry limit")


def _usage_event(
    record: dict[str, Any],
    inventory: dict[str, Any],
    reservation: dict[str, Any] | None,
    actual_amount: Decimal,
    *,
    outcome: str,
) -> dict[str, Any]:
    attribution = json.loads(inventory["attribution_json"])
    allocation = (
        reservation["allocation"]
        if reservation is not None
        else {
            "application": os.environ["FINOPS_APPLICATION"],
            "environment": os.environ["FINOPS_ENVIRONMENT"],
            "use_case": "agentcore-runtime-unreserved",
        }
    )
    return {
        "event_id": (
            f"runtime:{_digest(str(record['resource_arn']))}:"
            f"{record['session.id']}:{_usage_record_digest(record, actual_amount)}"
        ),
        "occurred_at": (
            record.get("event_timestamp") or record.get("timestamp") or "1970-01-01T00:00:00+00:00"
        ),
        "kind": "runtime",
        "service": "agentcore-runtime",
        "operation": "active-compute",
        "resource_ref": record["resource_arn"],
        "invocation_ref": record["session.id"],
        "agentcore": attribution,
        "quantities": {
            "runtime_vcpu_hours": _hours(
                record,
                "agent.runtime.vcpu.hours.used",
                "agent.runtime.vcpu.seconds.used",
                "vcpu.hours",
            ),
            "runtime_memory_gb_hours": _hours(
                record,
                "agent.runtime.memory.gb_hours.used",
                "agent.runtime.memory.gb_seconds.used",
                "memory.gb_hours",
            ),
        },
        "estimate": {
            "amount": actual_amount,
            "currency": "USD",
            "pricing_status": "priced",
            "rate_card_version": inventory.get("rate_card_version", "deployment-inventory"),
            "unpriced_units": [],
        },
        "allocation": allocation,
        "outcome": outcome,
        "attributes": {"telemetry_source": "agentcore-runtime-vended-usage-log"},
    }


def _clients():
    import boto3

    resource = boto3.resource("dynamodb")
    return resource.Table(os.environ["FINOPS_BUDGET_TABLE"])


def _process_record(table, item: dict[str, Any]) -> dict[str, Any]:
    record = _decode_record(str(item["data"]))
    resource_arn = str(record.get("resource_arn") or "")
    session_id = str(record.get("session.id") or "")
    if not resource_arn or not session_id:
        raise ValueError("USAGE_LOGS requires resource_arn and session.id")
    inventory = table.get_item(
        Key=_inventory_key(resource_arn),
        ConsistentRead=True,
    ).get("Item")
    if inventory is None:
        inventory = table.get_item(
            Key=_legacy_key("runtime-inventory", resource_arn, "runtime"),
            ConsistentRead=True,
        ).get("Item")
    if inventory is None:
        raise ValueError(f"no deployment inventory for Runtime {resource_arn}")
    correlation = table.get_item(
        Key=_session_key(resource_arn, session_id),
        ConsistentRead=True,
    ).get("Item")
    if correlation is None:
        for compatibility_key in (
            _v2_session_key(resource_arn, session_id),
            _legacy_key(
                "runtime-session",
                resource_arn,
                f"session#{session_id}",
            ),
        ):
            correlation = table.get_item(
                Key=compatibility_key,
                ConsistentRead=True,
            ).get("Item")
            if correlation is not None:
                break
    actual_amount = _actual_amount(record, inventory)
    reservation = None
    outcome = "unreserved"
    event_recorded = False
    settlement_ref = None
    if correlation is not None:
        if int(correlation.get("schema_version", 1)) >= 3:
            status_before = str(correlation.get("status", ""))
            reservation_jsons = _reservation_jsons(correlation)
            if reservation_jsons:
                reservation = json.loads(reservation_jsons[0])
            event = _usage_event(
                record,
                inventory,
                reservation,
                actual_amount,
                outcome="observed",
            )
            accumulated = _accumulate_usage(
                table,
                correlation,
                record,
                actual_amount,
                event,
            )
            event_recorded = True
            if not accumulated:
                outcome = "reconciled-replay"
            elif status_before in {"timed-out", "reconciled"} and not correlation.get(
                "active_reservation_ids"
            ):
                _settle_session(table, correlation, authoritative=True)
                outcome = "late-authoritative-reconciliation"
            elif correlation.get("active_reservation_ids"):
                outcome = "accumulated-active-session"
            else:
                outcome = "accumulated-pending-session"
        else:
            status = str(correlation.get("status", ""))
            reservation = json.loads(correlation["reservation_json"])
            settlement_ref = str(reservation["reservation_id"])
            if status == "pending":
                event = _usage_event(
                    record,
                    inventory,
                    reservation,
                    actual_amount,
                    outcome="observed",
                )
                transitioned = _transition(
                    table,
                    correlation=correlation,
                    actual_amount=actual_amount,
                    correlation_status="reconciled",
                    usage_event=event,
                )
                event_recorded = transitioned is not None
                outcome = "reconciled" if transitioned is not None else "unreserved"
            elif status == "reconciled":
                outcome = "reconciled-replay"
            elif status == "timed-out":
                outcome = "late-after-estimate-timeout"
    event = _usage_event(
        record,
        inventory,
        reservation,
        actual_amount,
        outcome="observed",
    )
    if not event_recorded:
        _enqueue_usage(
            table,
            event,
            settlement_ref=settlement_ref,
        )
    enriched = {
        **record,
        "deployment_inventory": json.loads(inventory["attribution_json"]),
        "reconciliation": {
            "status": outcome,
            "actual_amount": format(actual_amount, "f"),
        },
    }
    return {
        "recordId": item["recordId"],
        "result": "Ok",
        "data": base64.b64encode(
            (json.dumps(enriched, default=_json_default, separators=(",", ":")) + "\n").encode(
                "utf-8"
            )
        ).decode("ascii"),
    }


def _finalize_timeouts(table, limit: int = 100) -> int:
    now = datetime.now(UTC)
    response = table.query(
        IndexName="runtime-timeout-index",
        KeyConditionExpression="gsi1pk = :pending AND gsi1sk <= :cutoff",
        ExpressionAttributeValues={
            ":pending": "runtime-timeout#pending",
            ":cutoff": f"{int(now.timestamp()):020d}#~",
        },
        Limit=limit,
        ConsistentRead=False,
    )
    finalized = 0
    for correlation in response.get("Items", ()):
        if int(correlation.get("schema_version", 1)) >= 3:
            if correlation.get("active_reservation_ids"):
                continue
            settled = _settle_session(
                table,
                correlation,
                authoritative=None,
                expired_before=now,
            )
            if not settled:
                continue
            finalized += 1
            continue
        reservation = json.loads(correlation["reservation_json"])
        amount = Decimal(str(reservation["amount"]))
        event = _timeout_usage_event(
            reservation,
            correlation,
            amount,
            occurred_at=_correlation_expiry(correlation, fallback=now),
            telemetry_source="bounded-runtime-usage-timeout",
        )
        transitioned = _transition(
            table,
            correlation=correlation,
            actual_amount=amount,
            correlation_status="timed-out",
            usage_event=event,
        )
        if transitioned is None:
            continue
        finalized += 1
    return finalized


def handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """Transform Firehose usage records or finalize bounded pending sessions."""

    table = _clients()
    if event.get("source") == "aws.events":
        return {"finalized": _finalize_timeouts(table)}
    results = []
    for item in event.get("records", ()):
        try:
            results.append(_process_record(table, item))
        except Exception as error:
            print(
                json.dumps(
                    {
                        "event": "finops.runtime.processor.failed",
                        "record_id": item.get("recordId", ""),
                        "error_type": type(error).__name__,
                    },
                    separators=(",", ":"),
                )
            )
            results.append(
                {
                    "recordId": item.get("recordId", ""),
                    "result": "ProcessingFailed",
                    "data": item.get("data", ""),
                }
            )
    return {"records": results}


__all__ = ["handler"]
