"""X-0 frozen contracts: ControlBundle v1, the Clock port and AIGP's refusal catalogue."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from agentic_harness.core.clock import Clock, FixedClock, SystemClock
from agentic_harness.core.control_bundle import (
    BreachAction,
    BudgetLevel,
    BudgetRule,
    CallContext,
    ControlBundle,
    GuardrailRef,
    InterceptorRef,
    KeysStorageRules,
    MemoryRules,
)
from agentic_harness.core.control_profiles import ControlMode
from agentic_harness.core.refusals import REFUSAL_CATALOGUE, RefusalCode
from agentic_harness.shared.config.canonical import content_digest

ROOT = Path(__file__).parents[3]
SESSION_ID = "a" * 33
LAMBDA_ARN = "arn:aws:lambda:us-west-2:111122223333:function:request-interceptor:7"


def _full_bundle() -> ControlBundle:
    return ControlBundle(
        bundle_id="spoke-a",
        version=3,
        base_version=2,
        scope_ref="scope:spoke-a",
        hub_ref="hub@4",
        stages=("dev", "test", "prod"),
        denied_iam_actions=("iam:CreateUser",),
        guardrails=(GuardrailRef(guardrail_identifier="gr-1", version="2"),),
        interceptors=(InterceptorRef(function_arn=LAMBDA_ARN, code_sha256="x" * 44),),
        budgets=(BudgetRule(level=BudgetLevel.SESSION, scope_ref="spoke-a", limit_usd="1.50"),),
    )


def test_contract_json_schemas_are_frozen() -> None:
    # A changed digest means the v1 contract moved: add a new schema version instead.
    assert content_digest(ControlBundle.model_json_schema()) == (
        "sha256:54cd2c052c459273bd0460e6385120b07a421f551eafaddc73590b99b8b90b54"
    )


def test_bundle_round_trips_and_digest_is_stable() -> None:
    bundle = _full_bundle()
    restored = ControlBundle.model_validate_json(bundle.model_dump_json())
    assert restored == bundle
    assert restored.digest == bundle.digest
    assert ControlBundle(bundle_id="hub", version=1, scope_ref="scope:hub").digest == (
        "sha256:60bb5b9ca958875715035ca0e175fc97e69ef3faece7b8a170543afa9bfcc7aa"
    )
    assert bundle.ref == "spoke-a@3"


def test_stored_minimal_record_loads_with_safe_defaults() -> None:
    bundle = ControlBundle.model_validate({"bundle_id": "hub", "version": 1, "scope_ref": "s"})
    assert bundle.mode is ControlMode.ENFORCE
    assert bundle.keys_storage.customer_managed_keys_required
    assert bundle.sinks.xray_tracing_required
    assert not bundle.identity.on_behalf_of_allowed
    assert bundle.memory_rules.event_expiry_days == 7
    assert bundle.budgets == () and bundle.interceptors == ()
    assert (
        BudgetRule(level="agent", scope_ref="a", limit_usd=1).breach_action is BreachAction.REFUSE
    )


@pytest.mark.parametrize(
    "change",
    [
        {"unknown_field": 1},
        {"base_version": 3},
        {"hub_ref": "spoke-a@3"},
        {"stages": ("dev", "dev")},
        {"denied_iam_actions": ("CreateUser",)},
        {"schema_version": "aigp.control-bundle.v2"},
    ],
)
def test_bundle_refuses_invalid_records(change: dict) -> None:
    with pytest.raises(ValidationError):
        ControlBundle.model_validate({**_full_bundle().model_dump(), **change})


def test_version_pins_and_key_arns_are_enforced() -> None:
    with pytest.raises(ValidationError):
        GuardrailRef(guardrail_identifier="gr-1", version="DRAFT")
    with pytest.raises(ValidationError):
        InterceptorRef(function_arn=LAMBDA_ARN.rsplit(":", 1)[0], code_sha256="x" * 44)
    with pytest.raises(ValidationError):
        KeysStorageRules(kms_key_arns=("arn:aws:kms:us-west-2:111122223333:alias/data",))


def test_session_ref_binds_only_from_runtime_session_id() -> None:
    context = CallContext.from_runtime_session(SESSION_ID, workload_ref="workload:agent")
    assert context.session_ref == f"runtime-session:{SESSION_ID}"
    with pytest.raises(ValidationError):
        CallContext.from_runtime_session("too-short", workload_ref="workload:agent")
    with pytest.raises(ValidationError):
        CallContext(session_ref="x-aigp-journey-ref:abc", workload_ref="workload:agent")


def test_fixed_clock_is_deterministic_at_boundaries() -> None:
    boundary = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)
    clock = FixedClock(boundary)
    assert isinstance(clock, Clock) and isinstance(SystemClock(), Clock)
    before, after = (
        clock.advanced(-timedelta(microseconds=1)),
        clock.advanced(timedelta(microseconds=1)),
    )
    assert before.now() < clock.now() == boundary < after.now()
    with pytest.raises(ValueError):
        FixedClock(datetime(2026, 11, 4, 12, 0))


def test_refusal_catalogue_holds_aigp_codes_only_with_reason_and_docs_link() -> None:
    assert set(REFUSAL_CATALOGUE) == set(RefusalCode)
    table = (ROOT / "docs" / "error-table.md").read_text(encoding="utf-8")
    for code, entry in REFUSAL_CATALOGUE.items():
        assert entry.code is code and entry.reason
        path, anchor = entry.docs_link.split("#")
        assert (ROOT / path).is_file() and f'<a id="{anchor}"></a>`{code}`' in table
    # No entry maps an AWS error: entries carry no AWS code and use no AWS exception names.
    assert all(
        set(entry.model_dump()) == {"code", "reason", "docs_link"}
        for entry in REFUSAL_CATALOGUE.values()
    )
    assert not any(
        re.search(r"Exception$|^Access|Throttl|Validation", code) for code in RefusalCode
    )


def test_ctl8_memory_fields_are_digest_neutral_until_set() -> None:
    # Additive optional v1 fields: a bundle that leaves them unset keeps its stored digest and kit pins.
    plain = ControlBundle(bundle_id="hub", version=1, scope_ref="scope:hub")
    assert plain.digest == "sha256:60bb5b9ca958875715035ca0e175fc97e69ef3faece7b8a170543afa9bfcc7aa"
    assert "max_strategies" not in plain.model_dump()["memory_rules"]
    used = plain.model_copy(update={"memory_rules": MemoryRules(max_strategies=4)})
    assert used.digest != plain.digest
    assert ControlBundle.model_validate_json(used.model_dump_json()) == used


def test_ctl7_rate_limit_counts_are_digest_neutral_until_set() -> None:
    # Additive optional v1 fields (the CTL-8 precedent): a budget rule without counts keeps its digest.
    bundle = _full_bundle()
    assert bundle.digest == "sha256:d23cc579a34a23f90e9b85cb0b61da047e9c1b5a1237b5767507533336e67776"
    assert "requests_per_minute" not in bundle.model_dump()["budgets"][0]
    throttle = BudgetRule(level=BudgetLevel.LOB, scope_ref="spoke-a", limit_usd="1",
                          breach_action="throttle", requests_per_minute=60)
    used = bundle.model_copy(update={"budgets": (throttle,)})
    assert used.digest != bundle.digest
    assert ControlBundle.model_validate_json(used.model_dump_json()) == used
