"""Controlled public-SDK counter deltas; no provider requests or money writes."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from agentic_harness.governance.finops import CostReservation
from agentic_harness.governance.finops.providers.aws.dynamodb import DynamoDBBudgetLedger
from aigp_console_api.onboarding.native_budget_transition import (
    NativeBudgetCounterBaseline,
    counter_key,
    counter_values,
    validate_budget_transition,
)
from aigp_console_api.onboarding_contracts import content_digest

TABLE = "arn:aws:dynamodb:us-west-2:123456789012:table/controlled-budget"
NOW = datetime(2026, 10, 25, 23, 59, 59, tzinfo=UTC)


def reservation(ref, amount, *, day="day:2026-10-25", created=None):
    return CostReservation(
        reservation_id=ref, subject_ref="machine:controlled", amount=amount, currency="USD",
        allocation=dict(application="application:controlled", environment="production",
                        use_case="controlled", agent_ref="agent:controlled"),
        estimate=dict(amount=amount, rate_card_version="controlled-rate"),
        scope_refs=(dict(scope="application", subject_ref="application:controlled"),
                    dict(scope="agent", subject_ref="agent:controlled")),
        windows=tuple(dict(scope=scope, subject_ref=owner, window=period, key=key, limit="1")
                      for scope, owner in (
                          ("application", "application:controlled"), ("agent", "agent:controlled"))
                      for period, key in (("day", day), ("month", "month:2026-10"))),
        created_at=created or NOW + timedelta(seconds=1),
    )


def projection(key, *, spent="0.160005", reserved="0", version="4", updated=None):
    return {
        **{name: {"S": value} for name, value in key.items()},
        "schema_version": {"N": "2"}, "version": {"N": version},
        "updated_at": {"S": (updated or NOW - timedelta(minutes=1)).isoformat()},
        "limit": {"N": "1"}, "spent": {"N": spent}, "reserved": {"N": reserved},
    }


def inputs(*, crossover=False):
    first = reservation("controlled-gateway", "0.000005")
    second = reservation("controlled-tool", "0.16", day="day:2026-10-26" if crossover else "day:2026-10-25")
    baselines = tuple(
        NativeBudgetCounterBaseline(
            pin_ref="counter:" + str(index), table_arn=TABLE, key=counter_key(first, window),
            projection=projection(counter_key(first, window)),
            digest=content_digest(projection(counter_key(first, window))), observed_at=NOW,
        )
        for index, window in enumerate(first.windows)
    )
    evidence = {
        "request_ref": "provider-request:controlled-exact-native",
        "ordinary_traffic_verified": True, "evidence_class": "provider-live",
        "billing_class": "application-usage", "correlation_status": "settled",
        "ledger_ref": "ledger:controlled-budget",
        "budget_reservations": [first.model_dump(mode="json"), second.model_dump(mode="json")],
        "budget_committed_by_reservation": {first.reservation_id: "0.000005", second.reservation_id: "0.16"},
    }
    after = {}
    for baseline in baselines:
        relevant = tuple(value for value in (first, second)
                         if any(counter_key(value, window) == baseline.key for window in value.windows))
        total = Decimal("0.160005") + sum(
            (value.amount for value in relevant), Decimal(0),
        )
        after[baseline.pin_ref] = projection(
            baseline.key, spent=str(total), version=str(4 + 2 * len(relevant)),
            updated=NOW + timedelta(seconds=2),
        )
    return baselines, [evidence], after, {value.pin_ref: value.digest for value in baselines}


def validate(values):
    baselines, evidence, after, digests = values
    return validate_budget_transition(
        baselines, evidence, after, native_read_digests=digests, now=NOW + timedelta(seconds=3),
    )


def test_exact_public_sdk_reservations_add_only_own_settlements_to_all_four_counters():
    values = inputs()
    assert validate(values)
    assert {counter_values(value)["spent"] for value in values[2].values()} == {Decimal("0.320010")}
    # Repeated verification records are corroboration, not a second charge.
    assert validate((values[0], values[1] * 2, values[2], values[3]))


def test_optional_window_subject_uses_public_sdk_reservation_subject_and_validates_delta():
    values = inputs()
    for row in values[1][0]["budget_reservations"]:
        for window in row["windows"]:
            window.pop("subject_ref")
    native_reservation = CostReservation.model_validate(values[1][0]["budget_reservations"][0])
    baselines, after = [], {}
    for old, window in zip(values[0], native_reservation.windows, strict=True):
        # The released ledger is an independent codec oracle, without a client
        # construction, SDK I/O or a monetary operation.
        native_key = DynamoDBBudgetLedger._counter_key(native_reservation, window)
        assert counter_key(native_reservation, window) == native_key
        assert native_key["pk"].endswith("#machine%3Acontrolled")
        before = projection(native_key)
        baselines.append(NativeBudgetCounterBaseline(
            pin_ref=old.pin_ref, table_arn=TABLE, key=native_key,
            projection=before, digest=content_digest(before), observed_at=NOW,
        ))
        after[old.pin_ref] = projection(
            native_key, spent="0.320010", version="8", updated=NOW + timedelta(seconds=2),
        )
    assert validate((tuple(baselines), values[1], after,
                     {value.pin_ref: value.digest for value in baselines}))


def test_same_counter_keys_in_two_ledgers_cannot_borrow_one_settlement():
    values = inputs()
    baseline = values[0][0]
    foreign = NativeBudgetCounterBaseline.model_validate({
        **baseline.model_dump(mode="json"),
        "pin_ref": "counter:foreign-ledger",
        "table_arn": TABLE + "-foreign",
    })
    values[2][foreign.pin_ref] = deepcopy(values[2][baseline.pin_ref])
    values[3][foreign.pin_ref] = foreign.digest
    with pytest.raises(ValueError, match="one native ledger"):
        validate(((*values[0], foreign), values[1], values[2], values[3]))


def test_real_admitted_windows_survive_day_rollover_without_inventing_old_day_delta():
    values = inputs(crossover=True)
    assert validate(values)
    day = [value for ref, value in values[2].items()
           if values[0][int(ref.split(":")[1])].key["sk"].startswith("window#day")]
    assert {counter_values(value)["spent"] for value in day} == {Decimal("0.160010")}


@pytest.mark.parametrize("change", [
    ("spent", "0"), ("spent", "0.999"), ("reserved", "0.1"), ("limit", "2"),
    ("version", "4"), ("version", "9"), ("schema_version", "1"), ("pk", "budget#v2#foreign"),
    ("sk", "window#day:2026-10-26"), ("updated_at", "2025-01-01T00:00:00Z"),
    ("spent", "NaN"), ("version", "8.5"),
])
def test_resets_unrelated_delta_counter_debt_or_foreign_identity_reject(change):
    values = inputs()
    field, replacement = change
    tag = "S" if field in {"pk", "sk", "updated_at"} else "N"
    values[2]["counter:0"][field] = {tag: replacement}
    with pytest.raises(ValueError):
        validate(values)


@pytest.mark.parametrize("failure", [
    "baseline-hash", "missing-counter", "foreign-ledger", "foreign-reservation",
    "over-ceiling", "unpriced-outcome", "duplicate-reservation", "missing-amount",
    "old-reservation", "duplicate-window", "foreign-window-limit", "conflicting-evidence",
])
def test_exact_settlement_and_signed_baseline_inventory_are_mandatory(failure):
    values = inputs()
    baseline, evidence, after, digests = values
    document = evidence[0]
    if failure == "baseline-hash":
        digests["counter:0"] = "sha256:" + "0" * 64
    elif failure == "missing-counter":
        after.pop("counter:0")
    elif failure == "foreign-ledger":
        document["ledger_ref"] = "ledger:foreign"
    elif failure == "foreign-reservation":
        document["budget_reservations"][0]["allocation"]["application"] = "application:foreign"
    elif failure == "over-ceiling":
        document["budget_committed_by_reservation"]["controlled-tool"] = "0.17"
    elif failure == "unpriced-outcome":
        document["ordinary_traffic_verified"] = False
    elif failure == "duplicate-reservation":
        document["budget_reservations"].append(deepcopy(document["budget_reservations"][0]))
    elif failure == "missing-amount":
        document["budget_committed_by_reservation"].pop("controlled-tool")
    elif failure == "old-reservation":
        document["budget_reservations"][0]["created_at"] = (NOW - timedelta(seconds=1)).isoformat()
    elif failure == "duplicate-window":
        row = document["budget_reservations"][0]
        row["windows"].append(deepcopy(row["windows"][0]))
    elif failure == "foreign-window-limit":
        document["budget_reservations"][0]["windows"][0]["limit"] = "2"
    else:
        evidence.append(deepcopy(document))
        evidence[1]["budget_committed_by_reservation"]["controlled-tool"] = "0.15"
    with pytest.raises(ValueError):
        validate(values)


def test_unconsumed_old_day_window_remains_byte_identical():
    values = inputs()
    for row in values[1][0]["budget_reservations"]:
        for window in row["windows"]:
            if window["window"] == "day":
                window["key"] = "day:2026-10-26"
    for baseline in values[0]:
        if baseline.key["sk"].startswith("window#day"):
            values[2][baseline.pin_ref] = deepcopy(baseline.projection)
    assert validate(values)
    values[2]["counter:0"]["updated_at"] = {"S": NOW.isoformat()}
    with pytest.raises(ValueError):
        validate(values)


def test_baseline_closed_types_and_byte_digest_cannot_be_forged():
    baseline = inputs()[0][0].model_dump(mode="json")
    for field, value in (("digest", "sha256:" + "0" * 64), ("key", {"pk": "foreign", "sk": "window"}),
                         ("projection", {"spent": {"N": "0"}}), ("extra", "not-a-selector")):
        with pytest.raises((ValidationError, ValueError)):
            NativeBudgetCounterBaseline.model_validate({**baseline, field: value})


def test_saved_production_v2_counter_abi_with_installed_consumer_915_evidence_shape():
    # Recorded pre-acceptance projection, not a new provider observation. It
    # intentionally retains the original UNKNOWN charge and exact version4.
    original = {
        "limit": {"N": "1"},
        "pk": {"S": "budget#v2#application%3Afinops#environment%3Aproduction#application#_#application%3Afinops"},
        "reserved": {"N": "0"}, "schema_version": {"N": "2"},
        "sk": {"S": "window#day:2026-10-25"}, "spent": {"N": "0.160005"},
        "updated_at": {"S": "2026-10-25T15:08:59.862537+00:00"}, "version": {"N": "4"},
    }
    assert content_digest(original) == "sha256:1af368597c280fc3c7a3abc14237c66f055e7552b75895623b5e131cf378757e"
    baseline = NativeBudgetCounterBaseline(
        pin_ref="native:obligation:counter-0", table_arn=TABLE,
        key={name: original[name]["S"] for name in ("pk", "sk")}, projection=original,
        digest=content_digest(original), observed_at=NOW,
    )
    # The released adapter's sealed read_back evidence carries these PUBLIC
    # CostReservation documents and actual amounts; no effect.payload exists.
    evidence = inputs()[1][0]
    for row in evidence["budget_reservations"]:
        row["allocation"].update(application="application:finops", environment="environment:production",
                                 agent_ref="agent:finops-query")
        for window in row["windows"]:
            window["subject_ref"] = ("application:finops" if window["scope"] == "application"
                                     else "agent:finops-query")
        for scope in row["scope_refs"]:
            scope["subject_ref"] = ("application:finops" if scope["scope"] == "application"
                                    else "agent:finops-query")
    actual = deepcopy(original)
    actual.update(spent={"N": "0.320010"}, version={"N": "8"},
                  updated_at={"S": (NOW + timedelta(seconds=2)).isoformat()})
    assert validate_budget_transition(
        (baseline,), (evidence,), {baseline.pin_ref: actual},
        native_read_digests={baseline.pin_ref: baseline.digest}, now=NOW + timedelta(seconds=3),
    )
