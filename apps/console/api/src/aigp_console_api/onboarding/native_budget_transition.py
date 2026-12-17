"""Exact SDK v2 counter transitions for one independently verified operation.

These views confer no dispatch permission. The trusted owner captures a view
whose digest matches its signed native pin, before the intent transaction.
Completion can then account for that operation's reservations, without treating
an aggregate ledger counter as an immutable historical obligation.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from pydantic import AwareDatetime, model_validator

from agentic_harness.governance.finops import CostReservation
from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.contracts import Reference
from aigp_console_api.onboarding_contracts import Digest, content_digest

COUNTER_FIELDS = frozenset({
    "pk", "sk", "schema_version", "version", "updated_at", "limit", "reserved", "spent",
})


def counter_values(projection):
    """Decode only the public ledger's exact eight-field DynamoDB v2 view."""
    if not isinstance(projection, dict) or set(projection) != COUNTER_FIELDS:
        raise ValueError("A complete SDK v2 budget counter projection is required")
    values = {}
    for name, value in projection.items():
        tag = "S" if name in {"pk", "sk", "updated_at"} else "N"
        if not isinstance(value, dict) or set(value) != {tag} or not isinstance(value[tag], str):
            raise ValueError("Budget counter attributes require exact native scalar types")
        if tag == "S":
            values[name] = value[tag]
        else:
            try:
                number = Decimal(value[tag])
            except InvalidOperation:
                raise ValueError("Budget counter numeric value is invalid") from None
            if not number.is_finite() or number < 0:
                raise ValueError("Budget counter numeric value is invalid")
            values[name] = number
    if (values["schema_version"] != 2 or values["version"] < 1
            or values["version"] != values["version"].to_integral_value()
            or values["limit"] <= 0
            or values["spent"] + values["reserved"] > values["limit"]
            or not values["pk"].startswith("budget#v2#")
            or not values["sk"].startswith("window#")):
        raise ValueError("Budget counter identity, schema or bound is invalid")
    updated = datetime.fromisoformat(values["updated_at"])
    if updated.tzinfo is None:
        raise ValueError("Budget counter update time must be aware")
    values["updated_at"] = updated.astimezone(UTC)
    return values


class NativeBudgetCounterBaseline(ImmutableSchema):
    pin_ref: Reference
    table_arn: Reference
    key: dict[str, str]
    projection: dict[str, dict[str, str]]
    digest: Digest
    observed_at: AwareDatetime

    @model_validator(mode="after")
    def exact_native_counter(self):
        values = counter_values(self.projection)
        if (set(self.key) != {"pk", "sk"}
                or self.key != {name: values[name] for name in ("pk", "sk")}
                or self.digest != content_digest(self.projection)
                or values["updated_at"] > self.observed_at
                or not self.table_arn.startswith("arn:aws:dynamodb:")
                or ":table/" not in self.table_arn):
            raise ValueError("Captured budget counter differs from its exact native key/digest")
        return self


def counter_key(reservation, window):
    """Use the actual admitted window; never derive it from completion time."""
    allocation = reservation.allocation
    namespace = "#".join(quote(value or "_", safe="-_.~") for value in (
        allocation.application, allocation.environment, window.scope.value,
        allocation.tenant_ref, window.subject_ref or reservation.subject_ref,
    ))
    return {"pk": "budget#v2#" + namespace, "sk": "window#" + window.key}


def validate_budget_transition(
    baselines, evidence_documents, current_projections, *, native_read_digests, now,
):
    """Validate the exact reserve+commit delta from sealed current-effect proof.

    The coordinator supplies only artifacts attached to this operation's exact
    verified effect. The trusted native owner supplies independently re-read
    projections at these immutable keys. No native selector comes from HTTP.
    """
    return _validate_budget_transition(
        baselines, evidence_documents, current_projections,
        native_read_digests=native_read_digests, now=now, terminal_nonacceptance=False)


def validate_nonacceptance_budget_transition(
    baselines, evidence_documents, current_projections, *, native_read_digests, now,
):
    """Known native settlement is accounting evidence, never business verification.

    The independent owner authenticates these documents with the distinct
    terminal-resolution statement, after binding the exact original dispatch.
    """
    return _validate_budget_transition(
        baselines, evidence_documents, current_projections,
        native_read_digests=native_read_digests, now=now, terminal_nonacceptance=True)


def _validate_budget_transition(
    baselines, evidence_documents, current_projections, *, native_read_digests, now,
    terminal_nonacceptance,
):
    if now.tzinfo is None:
        raise ValueError("Completion requires a trusted aware clock")
    baselines = tuple(NativeBudgetCounterBaseline.model_validate(
        value.model_dump(mode="json") if isinstance(value, NativeBudgetCounterBaseline) else value
    ) for value in baselines)
    refs = tuple(value.pin_ref for value in baselines)
    keys = tuple((value.table_arn, tuple(sorted(value.key.items()))) for value in baselines)
    if not baselines or len(set(refs)) != len(refs) or len(set(keys)) != len(keys):
        raise ValueError("Exact unique captured budget counters are required")
    if set(current_projections) != set(refs):
        raise ValueError("Completion must re-read every captured counter exactly")
    for baseline in baselines:
        if (native_read_digests.get(baseline.pin_ref) != baseline.digest
                or baseline.observed_at > now):
            raise ValueError("Captured baseline differs from the signed owner fingerprint")

    reservations, commitments = {}, {}
    expected_ledger_arns = {value.table_arn for value in baselines}
    if len(expected_ledger_arns) != 1:
        raise ValueError("One operation's captured counters must belong to one native ledger")
    for evidence in evidence_documents:
        disposition_ok = (
            isinstance(evidence, dict)
            and (evidence.get("schema_version") == "aigp.native-settlement-nonacceptance.v1"
                 and evidence.get("native_outcome") == "succeeded"
                 and "ordinary_traffic_verified" not in evidence)
            if terminal_nonacceptance else (
                isinstance(evidence, dict) and evidence.get("ordinary_traffic_verified") is True)
        )
        if (not disposition_ok
                or evidence.get("evidence_class") != "provider-live"
                or evidence.get("billing_class") != "application-usage"
                or evidence.get("correlation_status") != "settled"
                or not isinstance(evidence.get("request_ref"), str)
                or not evidence["request_ref"].startswith("provider-request:")):
            raise ValueError("Exact independently authenticated provider-live settlement evidence is required")
        amount_map = evidence.get("budget_committed_by_reservation")
        source = evidence.get("budget_reservations")
        if not isinstance(source, list) or not source or not isinstance(amount_map, dict):
            raise ValueError("Settlement must expose its complete SDK reservation inventory")
        parsed = tuple(CostReservation.model_validate(value) for value in source)
        identifiers = tuple(value.reservation_id for value in parsed)
        if len(set(identifiers)) != len(identifiers) or set(amount_map) != set(identifiers):
            raise ValueError("Settlement cannot duplicate or omit reservation identities")
        ledger = evidence.get("ledger_ref")
        if not isinstance(ledger, str) or not any(
            ledger in {arn, "ledger:" + arn.split(":table/", 1)[1]}
            for arn in expected_ledger_arns
        ):
            raise ValueError("Settlement belongs to another native ledger")
        for reservation in parsed:
            if reservation.created_at.tzinfo is None or reservation.created_at > now:
                raise ValueError("Settlement reservation time is invalid")
            dimensions = tuple(tuple(sorted(counter_key(reservation, window).items()))
                               for window in reservation.windows)
            if not dimensions or len(set(dimensions)) != len(dimensions):
                raise ValueError("Settlement contains repeated admitted windows")
            try:
                actual = Decimal(str(amount_map[reservation.reservation_id]))
            except InvalidOperation:
                raise ValueError("Settlement amount is invalid") from None
            if not actual.is_finite() or not 0 <= actual <= reservation.amount:
                raise ValueError("Settlement exceeds its original reservation ceiling")
            prior = reservations.get(reservation.reservation_id)
            if prior is not None:
                # A repeated verification check may describe the same immutable
                # settlement; it never adds that amount a second time.
                if prior != reservation or commitments[reservation.reservation_id] != actual:
                    raise ValueError("Verification records conflict on their reservation")
                continue
            reservations[reservation.reservation_id] = reservation
            commitments[reservation.reservation_id] = actual
    if not reservations:
        raise ValueError("Completion cannot infer a settlement from counter growth")

    for baseline in baselines:
        before = counter_values(baseline.projection)
        after = counter_values(current_projections[baseline.pin_ref])
        relevant = tuple(
            reservation for reservation in reservations.values()
            if any(counter_key(reservation, window) == baseline.key for window in reservation.windows)
        )
        if any(reservation.created_at < baseline.observed_at for reservation in relevant):
            raise ValueError("A settlement predates the captured dispatch baseline")
        if any(window.limit != before["limit"]
               for reservation in relevant for window in reservation.windows
               if counter_key(reservation, window) == baseline.key):
            raise ValueError("Admitted window changes the original counter limit")
        delta = sum((commitments[value.reservation_id] for value in relevant), Decimal(0))
        if (after["pk"] != before["pk"] or after["sk"] != before["sk"]
                or after["schema_version"] != before["schema_version"]
                or after["limit"] != before["limit"]
                or after["reserved"] != before["reserved"]
                or after["spent"] != before["spent"] + delta
                or after["version"] != before["version"] + 2 * len(relevant)
                or not before["updated_at"] <= after["updated_at"] <= now):
            raise ValueError("Native budget counter differs from this operation's exact delta")
        if not relevant and current_projections[baseline.pin_ref] != baseline.projection:
            raise ValueError("An unconsumed historical window changed")
    return True
