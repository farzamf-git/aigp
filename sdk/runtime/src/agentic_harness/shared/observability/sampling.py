"""Provider-neutral trace recording, ingestion, and indexing profiles."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

from pydantic import Field, computed_field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class SamplingProfileName(StrEnum):
    """Reusable sampling profile names."""

    COMPLETE = "complete"
    SAMPLED = "sampled"
    LOCAL = "local"


class HeadSamplerKind(StrEnum):
    """Host SDK head-sampler strategies represented by the specification."""

    ALWAYS_ON = "always_on"
    PARENT_BASED_RATIO = "parent_based_ratio"


class ExportMode(StrEnum):
    """Where a host may export telemetry for this profile."""

    NETWORK = "network"
    IN_MEMORY = "in_memory"


class SamplingProfileSpec(ImmutableSchema):
    """Separate controls for recording, span ingestion, summaries, and audit.

    A host adapter maps this plain specification to its OpenTelemetry SDK and
    AWS deployment settings. The specification itself installs no provider,
    sampler, processor, or exporter.
    """

    name: SamplingProfileName
    head_sampler: HeadSamplerKind
    head_sample_ratio: float = Field(ge=0.0, le=1.0)
    transaction_search_ingestion_ratio: float = Field(ge=0.0, le=1.0)
    trace_summary_index_ratio: float = Field(ge=0.0, le=1.0)
    durable_audit_complete: bool = True
    export_mode: ExportMode
    priority_event_names: frozenset[str] = Field(default_factory=frozenset)
    deterministic_test_ids: bool = False
    description: str = Field(min_length=1, max_length=1024)

    @model_validator(mode="after")
    def _validate_profile_contract(self) -> SamplingProfileSpec:
        if self.head_sampler is HeadSamplerKind.ALWAYS_ON and self.head_sample_ratio != 1.0:
            raise ValueError("always_on head sampling requires ratio 1.0")
        if self.name is SamplingProfileName.COMPLETE:
            if (
                self.head_sample_ratio != 1.0
                or self.transaction_search_ingestion_ratio != 1.0
                or not self.durable_audit_complete
                or self.export_mode is not ExportMode.NETWORK
            ):
                raise ValueError(
                    "complete requires all recorded spans ingested, complete audit, "
                    "and network export"
                )
        if self.name is SamplingProfileName.LOCAL:
            if (
                self.head_sample_ratio != 1.0
                or self.transaction_search_ingestion_ratio != 0.0
                or self.trace_summary_index_ratio != 0.0
                or self.export_mode is not ExportMode.IN_MEMORY
            ):
                raise ValueError(
                    "local requires full local recording with no network ingestion/indexing"
                )
        return self

    @computed_field
    @property
    def can_claim_complete_trace_coverage(self) -> bool:
        """Whether every application-created span is recorded and ingested."""

        return (
            self.head_sample_ratio == 1.0
            and self.transaction_search_ingestion_ratio == 1.0
            and self.export_mode is ExportMode.NETWORK
        )


COMPLETE_SAMPLING = SamplingProfileSpec(
    name=SamplingProfileName.COMPLETE,
    head_sampler=HeadSamplerKind.ALWAYS_ON,
    head_sample_ratio=1.0,
    transaction_search_ingestion_ratio=1.0,
    trace_summary_index_ratio=0.05,
    export_mode=ExportMode.NETWORK,
    description=(
        "Record every application-created span, ingest every recorded span, "
        "and retain complete durable audit; trace-summary indexing remains a "
        "separate cost control."
    ),
)

SAMPLED_SAMPLING = SamplingProfileSpec(
    name=SamplingProfileName.SAMPLED,
    head_sampler=HeadSamplerKind.PARENT_BASED_RATIO,
    head_sample_ratio=0.1,
    transaction_search_ingestion_ratio=1.0,
    trace_summary_index_ratio=0.05,
    export_mode=ExportMode.NETWORK,
    priority_event_names=frozenset(
        {
            "authorization.denied",
            "authority.revoked",
            "authority.stale",
            "hitl.requested",
            "journey.failed",
            "response.release.denied",
        }
    ),
    description=(
        "Parent-based operational sampling. Hosts should make high-risk work "
        "known before span creation or use a reviewed recording strategy; this "
        "profile does not claim complete trace coverage."
    ),
)

LOCAL_SAMPLING = SamplingProfileSpec(
    name=SamplingProfileName.LOCAL,
    head_sampler=HeadSamplerKind.ALWAYS_ON,
    head_sample_ratio=1.0,
    transaction_search_ingestion_ratio=0.0,
    trace_summary_index_ratio=0.0,
    export_mode=ExportMode.IN_MEMORY,
    deterministic_test_ids=True,
    description=(
        "Record locally for deterministic schema, redaction, linking, and "
        "completeness tests without a network exporter."
    ),
)

SAMPLING_PROFILES: Mapping[SamplingProfileName, SamplingProfileSpec] = MappingProxyType(
    {
        profile.name: profile
        for profile in (
            COMPLETE_SAMPLING,
            SAMPLED_SAMPLING,
            LOCAL_SAMPLING,
        )
    }
)


def sampling_profile(
    name: SamplingProfileName | str,
) -> SamplingProfileSpec:
    """Return a reusable profile by name."""

    resolved = SamplingProfileName(name)
    return SAMPLING_PROFILES[resolved]
