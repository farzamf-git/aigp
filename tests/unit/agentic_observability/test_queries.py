"""Versioned observability query catalog tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agentic_harness.shared.observability import (
    CLOUDTRAIL_REQUEST_JOIN,
    JOURNEY_TIMELINE,
    QUERY_CATALOG,
    QueryBackend,
    QueryDefinition,
    QueryParameter,
    QueryParameterKind,
    query_definition,
)


def test_catalog_contains_required_investigation_queries() -> None:
    assert set(QUERY_CATALOG) == {
        "authorization.decisions",
        "cloudtrail.request_join",
        "identity.continuity_gaps",
        "journey.timeline",
    }
    assert query_definition("journey.timeline") is JOURNEY_TIMELINE


def test_journey_query_validates_and_renders_opaque_reference() -> None:
    rendered = JOURNEY_TIMELINE.render(journey_id="jrn_abc-123")

    assert "{{journey_id}}" not in rendered
    assert "filterIndex journey_id = 'jrn_abc-123'" in rendered
    with pytest.raises(ValueError, match="opaque reference"):
        JOURNEY_TIMELINE.render(journey_id='jrn" | limit 1')


def test_cloudtrail_query_validates_identifier_window_and_request_id() -> None:
    rendered = CLOUDTRAIL_REQUEST_JOIN.render(
        cloudtrail_table="audit.cloudtrail_events",
        start_time="2026-09-21T00:00:00Z",
        end_time="2026-09-21T01:00:00Z",
        aws_request_id="request-123",
    )

    assert "FROM audit.cloudtrail_events" in rendered
    assert "requestid = 'request-123'" in rendered
    with pytest.raises(ValueError, match="AWS/Athena identifier"):
        CLOUDTRAIL_REQUEST_JOIN.render(
            cloudtrail_table="audit.events; DROP TABLE x",
            start_time="2026-09-21T00:00:00Z",
            end_time="2026-09-21T01:00:00Z",
            aws_request_id="request-123",
        )


def test_query_definition_requires_exact_declared_placeholders() -> None:
    with pytest.raises(ValidationError, match="must match exactly"):
        QueryDefinition(
            query_id="bad.query",
            title="Bad",
            description="Bad query declaration.",
            backend=QueryBackend.CLOUDWATCH_LOGS_INSIGHTS,
            query="filter journey_id = {{journey_id}}",
        )

    with pytest.raises(ValueError, match="do not match"):
        JOURNEY_TIMELINE.render(journey_id="jrn_1", unexpected="value")


def test_query_parameter_contract_is_immutable() -> None:
    parameter = QueryParameter(
        name="journey_id",
        kind=QueryParameterKind.OPAQUE_REFERENCE,
    )
    with pytest.raises(ValidationError):
        parameter.name = "changed"  # type: ignore[misc]
