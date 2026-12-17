"""Composition model for AWS observability destinations."""

from __future__ import annotations

from pydantic import model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.observability.integrations.aws.application_signals import (
    ApplicationSignalsSpec,
)
from agentic_harness.shared.observability.integrations.aws.destinations import AwsDestinationSpec
from agentic_harness.shared.observability.integrations.aws.log_groups import LogGroupSpec
from agentic_harness.shared.observability.integrations.aws.transaction_search import (
    TransactionSearchSpec,
)


class AwsObservabilityTopologySpec(ImmutableSchema):
    """Declarative AWS topology consumed by deployment/application adapters."""

    destinations: tuple[AwsDestinationSpec, ...] = ()
    log_groups: tuple[LogGroupSpec, ...] = ()
    transaction_search: TransactionSearchSpec | None = None
    application_signals: ApplicationSignalsSpec | None = None

    @model_validator(mode="after")
    def _validate_unique_resources(self) -> AwsObservabilityTopologySpec:
        destination_ids = [item.destination_id for item in self.destinations]
        if len(destination_ids) != len(set(destination_ids)):
            raise ValueError("AWS destination_id values must be unique")
        log_group_names = [item.name for item in self.log_groups]
        if len(log_group_names) != len(set(log_group_names)):
            raise ValueError("CloudWatch log group names must be unique")
        return self
