"""AWS Transaction Search evidence normalization remains strict and reusable."""

from agentic_harness_testing.integrations.aws import (
    normalize_transaction_search_span_rows,
)


def _row(**overrides: str) -> dict[str, str]:
    return {
        "name": "agent.invoke",
        "traceId": "a" * 32,
        "spanId": "1" * 16,
        "parentSpanId": "2" * 16,
        "startTimeUnixNano": "100",
        "endTimeUnixNano": "200",
        "durationNano": "100",
        "status.code": "UNSET",
        "journey_id": "jrn_test",
        **overrides,
    }


def test_equivalent_direct_and_translated_rows_are_coalesced() -> None:
    translated = _row()
    direct = _row(
        startTimeUnixNano="109",
        endTimeUnixNano="207",
        durationNano="98",
        scope_name="app.scope",
        service_name="app-worker",
        principal_ref="ref_principal",
    )

    result = normalize_transaction_search_span_rows(
        (translated, direct),
        identity_and_correlation_fields=("journey_id", "principal_ref"),
    )

    assert result.rows == (direct,)
    assert result.summary() == {
        "raw_span_count": 2,
        "normalized_span_count": 1,
        "coalesced_equivalent_representation_count": 1,
        "conflicting_duplicate_span_key_count": 0,
    }


def test_conflicting_topology_is_never_hidden() -> None:
    result = normalize_transaction_search_span_rows(
        (_row(), _row(parentSpanId="3" * 16)),
        identity_and_correlation_fields=("journey_id",),
    )

    assert len(result.rows) == 2
    assert result.conflicting_duplicate_span_key_count == 1


def test_complementary_optional_fields_are_preserved() -> None:
    result = normalize_transaction_search_span_rows(
        (
            _row(scope_name="app.scope"),
            _row(service_name="app-worker"),
        )
    )

    assert result.rows[0]["scope_name"] == "app.scope"
    assert result.rows[0]["service_name"] == "app-worker"
