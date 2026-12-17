"""Sampling profile specification tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agentic_harness.shared.observability import (
    COMPLETE_SAMPLING,
    LOCAL_SAMPLING,
    SAMPLED_SAMPLING,
    ExportMode,
    HeadSamplerKind,
    SamplingProfileName,
    SamplingProfileSpec,
    sampling_profile,
)


def test_complete_profile_separates_ingestion_from_summary_indexing() -> None:
    assert COMPLETE_SAMPLING.head_sample_ratio == 1.0
    assert COMPLETE_SAMPLING.transaction_search_ingestion_ratio == 1.0
    assert COMPLETE_SAMPLING.trace_summary_index_ratio < 1.0
    assert COMPLETE_SAMPLING.durable_audit_complete
    assert COMPLETE_SAMPLING.can_claim_complete_trace_coverage


def test_sampled_profile_never_claims_complete_coverage() -> None:
    assert SAMPLED_SAMPLING.head_sampler is HeadSamplerKind.PARENT_BASED_RATIO
    assert "authorization.denied" in SAMPLED_SAMPLING.priority_event_names
    assert not SAMPLED_SAMPLING.can_claim_complete_trace_coverage


def test_local_profile_has_no_network_ingestion() -> None:
    assert sampling_profile("local") is LOCAL_SAMPLING
    assert LOCAL_SAMPLING.export_mode is ExportMode.IN_MEMORY
    assert LOCAL_SAMPLING.transaction_search_ingestion_ratio == 0.0
    assert LOCAL_SAMPLING.deterministic_test_ids


def test_complete_and_local_invariants_are_enforced() -> None:
    with pytest.raises(ValidationError, match="complete requires"):
        SamplingProfileSpec(
            name=SamplingProfileName.COMPLETE,
            head_sampler=HeadSamplerKind.PARENT_BASED_RATIO,
            head_sample_ratio=0.5,
            transaction_search_ingestion_ratio=1.0,
            trace_summary_index_ratio=0.05,
            export_mode=ExportMode.NETWORK,
            description="Invalid complete profile.",
        )

    with pytest.raises(ValidationError, match="local requires"):
        SamplingProfileSpec(
            name=SamplingProfileName.LOCAL,
            head_sampler=HeadSamplerKind.ALWAYS_ON,
            head_sample_ratio=1.0,
            transaction_search_ingestion_ratio=1.0,
            trace_summary_index_ratio=0.0,
            export_mode=ExportMode.IN_MEMORY,
            description="Invalid local profile.",
        )
