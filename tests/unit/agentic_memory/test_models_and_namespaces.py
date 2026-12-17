"""Model invariants and safe namespace rendering."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from agentic_harness.execution.memory import (
    EventPayload,
    MemoryEvent,
    MemoryQuery,
    MetadataFilter,
    MetadataOperator,
    NamespaceTemplate,
    validate_namespace,
)
from agentic_harness.execution.memory.errors import MemoryConfigurationError


def test_event_payload_requires_exactly_one_content_type():
    with pytest.raises(ValidationError, match="exactly one"):
        EventPayload()
    with pytest.raises(ValidationError, match="exactly one"):
        EventPayload(text="hello", role="USER", json_content={"also": "set"})
    with pytest.raises(ValidationError, match="supplied together"):
        EventPayload(text="hello")

    event = MemoryEvent(
        actor_id="tenant-a/user-1",
        session_id="session-1",
        payload=(EventPayload(text="hello", role="USER"),),
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
    )
    assert event.payload[0].role == "USER"


def test_metadata_filter_operator_contract_and_query_namespace_exclusion():
    with pytest.raises(ValidationError, match="requires a value"):
        MetadataFilter(key="status", operator=MetadataOperator.EQUALS)
    with pytest.raises(ValidationError, match="does not accept"):
        MetadataFilter(key="status", operator=MetadataOperator.EXISTS, value="x")
    with pytest.raises(ValidationError, match="not both"):
        MemoryQuery(query="x", namespace="/a", namespace_path="/a/*")


def test_namespace_template_renders_only_exact_bounded_variables():
    template = NamespaceTemplate(
        template="/tenants/{tenant}/actors/{actor}/facts",
        allowed_values={"tenant": ("tenant-a",)},
        variable_patterns={"actor": r"user-[0-9]+"},
    )
    assert template.variables == ("tenant", "actor")
    assert template.render({"tenant": "tenant-a", "actor": "user-42"}) == (
        "/tenants/tenant-a/actors/user-42/facts"
    )

    with pytest.raises(MemoryConfigurationError, match="exactly"):
        template.render({"tenant": "tenant-a"})
    with pytest.raises(MemoryConfigurationError, match="not allowed"):
        template.render({"tenant": "tenant-b", "actor": "user-42"})
    with pytest.raises(MemoryConfigurationError, match="does not match"):
        template.render({"tenant": "tenant-a", "actor": "service-42"})


def test_namespace_rejects_write_wildcards_and_unsafe_segments():
    assert validate_namespace("/tenants/a/facts") == "/tenants/a/facts"
    assert validate_namespace("/tenants/*/facts", allow_wildcards=True)
    with pytest.raises(MemoryConfigurationError, match="wildcards"):
        validate_namespace("/tenants/*/facts")
    with pytest.raises(MemoryConfigurationError, match="unsafe"):
        validate_namespace("/tenants//facts")
