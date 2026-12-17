"""CloudWatch Transaction Search specification."""

from __future__ import annotations

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class TransactionSearchSpec(ImmutableSchema):
    """Host/deployment intent for CloudWatch Transaction Search.

    Transaction Search receives spans that the application SDK recorded. This
    model therefore keeps recorded-span ingestion distinct from trace-summary
    indexing and from the SDK head-sampling decision.
    """

    enabled: bool
    spans_log_group_name: str = Field(default="aws/spans", min_length=1, max_length=512)
    recorded_span_ingestion_ratio: float = Field(default=1.0, ge=0.0, le=1.0)
    trace_summary_index_ratio: float = Field(default=0.05, ge=0.0, le=1.0)
    preserve_span_links: bool = True
    require_xray_compatible_trace_ids: bool = True
    kms_key_ref: str | None = Field(default=None, max_length=512)

    @model_validator(mode="after")
    def _validate_enabled_state(self) -> TransactionSearchSpec:
        if not self.enabled and (
            self.recorded_span_ingestion_ratio != 0.0 or self.trace_summary_index_ratio != 0.0
        ):
            raise ValueError("disabled Transaction Search requires zero ingestion and indexing")
        return self
