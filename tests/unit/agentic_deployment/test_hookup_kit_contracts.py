"""X-0 frozen contracts: HookupKit v1, PlatformFactsReceipt v1 and ConformanceReport v1."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from agentic_harness.shared.config.canonical import content_digest
from agentic_harness_delivery.ci.release.conformance import (
    ConformanceCheck,
    ConformanceReport,
    ConformanceStatus,
)
from agentic_harness_delivery.deployment.hookup_kit import (
    BindingState,
    HookupKit,
    PlatformFactsReceipt,
)

DIGEST = "sha256:" + "0" * 64
NOW = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)


def _kit(**change) -> HookupKit:
    fields = {
        "kit_id": "kit-1",
        "use_case_ref": "use-case:demo",
        "agent_ref": "agent:demo",
        "package_ref": "package:demo@1",
        "package_digest": DIGEST,
        "signing_key_ref": "key:build-package",
        "control_bundle_ref": "spoke-a@3",
        "approved_bundle_version": 3,
        "control_bundle_digest": DIGEST,
        "release_seq": 1,
        "stages": ("dev", "test", "prod"),
    }
    return HookupKit.model_validate({**fields, **change})


def _receipt(**change) -> PlatformFactsReceipt:
    fields = {
        "receipt_id": "r-1",
        "kit_digest": DIGEST,
        "stage": "dev",
        "account_id": "111122223333",
        "region": "us-west-2",
        "release_seq": 1,
        "attempt_seq": 1,
        "client_config_version": 1,
        "observed_at": NOW,
    }
    return PlatformFactsReceipt.model_validate({**fields, **change})


def _report(*statuses: ConformanceStatus) -> ConformanceReport:
    return ConformanceReport(
        report_id="c-1",
        subject_ref="kit-1",
        subject_digest=DIGEST,
        control_bundle_ref="spoke-a@3",
        control_bundle_digest=DIGEST,
        checks=tuple(
            ConformanceCheck(
                check_id=f"c{i}", status=status, reason="" if status == "pass" else "why"
            )
            for i, status in enumerate(statuses)
        ),
        generated_at=NOW,
    )


def test_contract_json_schemas_are_frozen() -> None:
    # A changed digest means a v1 contract moved: add a new schema version instead.
    assert {
        model.__name__: content_digest(model.model_json_schema())
        for model in (HookupKit, PlatformFactsReceipt, ConformanceReport)
    } == {
        # DR26 added the optional docs_manifest: old payloads still validate and keep their digest (test below).
        "HookupKit": "sha256:ac879103005b36a0e9e361e4cc9ee17707c1c30cb9628cb837544bcfa8b7f7d2",
        "PlatformFactsReceipt": "sha256:25c620554e30c3afb47ddce497e21ac908977991d44bbf784c38e31c5e749458",
        "ConformanceReport": "sha256:56cd4cf9a581a3a9e95ee5a803bee2890523cf3f3864ec58ad58fff877d64ce2",
    }


@pytest.mark.parametrize("model", [_kit(), _receipt(), _report(ConformanceStatus.PASS)])
def test_round_trip_and_digest_stability(model) -> None:
    restored = type(model).model_validate_json(model.model_dump_json())
    assert restored == model and restored.digest == model.digest


def test_a_kit_without_docs_keeps_its_pre_dr26_digest_and_a_docs_change_moves_it() -> None:
    assert _kit().digest == "sha256:389d24eecbf0c06e2e50c29595885f08f6b433fe1f5e96f4854ba55537af0b91"
    docs = {"digest": "sha256:" + "d" * 64, "documents": 10}
    pinned = _kit(docs_manifest=docs)
    assert pinned.digest != _kit().digest
    assert _kit(docs_manifest={**docs, "digest": "sha256:" + "e" * 64}).digest != pinned.digest
    with pytest.raises(ValidationError):
        _kit(docs_manifest={**docs, "documents": 0})


def test_receipt_defaults_to_quarantined_binding_and_requires_utc() -> None:
    assert _receipt().binding_state is BindingState.QUARANTINED
    with pytest.raises(ValidationError):
        _receipt(observed_at=datetime(2026, 11, 4, 12, 0))
    with pytest.raises(ValidationError):
        _receipt(attempt_seq=0)


def test_kit_refuses_invalid_records() -> None:
    for change in (
        {"stages": ()},
        {"stages": ("dev", "dev")},
        {"package_digest": "abc"},
        {"extra": 1},
    ):
        with pytest.raises(ValidationError):
            _kit(**change)


def test_unknown_stays_unknown_and_fail_wins() -> None:
    assert (
        _report(ConformanceStatus.PASS, ConformanceStatus.NOT_APPLICABLE).status
        is ConformanceStatus.PASS
    )
    assert (
        _report(ConformanceStatus.PASS, ConformanceStatus.UNKNOWN).status
        is ConformanceStatus.UNKNOWN
    )
    assert (
        _report(ConformanceStatus.UNKNOWN, ConformanceStatus.FAIL).status is ConformanceStatus.FAIL
    )
    with pytest.raises(ValidationError):
        ConformanceCheck(check_id="c", status=ConformanceStatus.FAIL)
