"""Provider-neutral deployment specifications for identity-aware observability.

The models in this module describe *intent*.  They do not create SDK clients,
resolve references, or call a cloud provider.  A host adapter can translate the
same immutable plan to CloudFormation, CDK, Terraform, or another deployment
mechanism while keeping application names and credentials outside this package.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum

_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")
_FIELD_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,127}$")
_STANDARD_CLOUDWATCH_STATISTICS = frozenset({"SampleCount", "Average", "Sum", "Minimum", "Maximum"})
_PERCENTILE_STATISTIC = re.compile(
    r"^p(?P<value>(?:100(?:\.0{1,2})?)|(?:[0-9]{1,2}(?:\.[0-9]{1,2})?))$"
)


def _require_id(value: str, label: str) -> None:
    if not _ID_PATTERN.fullmatch(value):
        raise ValueError(f"{label} must be a portable lowercase identifier")


def _require_ref(value: str | None, label: str) -> None:
    if value is not None and (not value.strip() or len(value) > 512):
        raise ValueError(f"{label} must contain 1-512 characters when configured")


def _unique(values: tuple[str, ...], label: str) -> None:
    if len(values) != len(set(values)):
        raise ValueError(f"{label} values must be unique")


def _valid_cloudwatch_statistic(value: str) -> bool:
    if value in _STANDARD_CLOUDWATCH_STATISTICS:
        return True
    match = _PERCENTILE_STATISTIC.fullmatch(value)
    return match is not None and 0 <= float(match.group("value")) <= 100


class TelemetrySignal(StrEnum):
    """Portable telemetry and evidence signal families."""

    LOGS = "logs"
    METRICS = "metrics"
    TRACES = "traces"
    AUDIT = "audit"
    APPLICATION_SIGNALS = "application_signals"


class DestinationOwnership(StrEnum):
    """Lifecycle owner for a telemetry destination."""

    WORKLOAD = "workload"
    PROVIDER = "provider"
    CENTRAL_PLATFORM = "central_platform"


class LogStorageClass(StrEnum):
    """Portable log-storage capability profiles."""

    STANDARD = "standard"
    INFREQUENT_ACCESS = "infrequent_access"
    DELIVERY = "delivery"


class InstrumentationMode(StrEnum):
    """How service instrumentation is installed."""

    MANUAL = "manual"
    AUTO = "auto"


@dataclass(frozen=True, slots=True)
class TelemetryDestinationSpec:
    """One logical destination resolved by a deployment adapter."""

    destination_id: str
    provider: str
    destination_type: str
    signals: frozenset[TelemetrySignal]
    ownership: DestinationOwnership
    resource_ref: str | None = None
    account_ref: str | None = None
    region_ref: str | None = None
    kms_key_ref: str | None = None
    access_role_ref: str | None = None
    required: bool = True

    def __post_init__(self) -> None:
        _require_id(self.destination_id, "destination_id")
        _require_id(self.provider, "provider")
        _require_id(self.destination_type, "destination_type")
        if not self.signals:
            raise ValueError("telemetry destination requires at least one signal")
        for label, value in (
            ("resource_ref", self.resource_ref),
            ("account_ref", self.account_ref),
            ("region_ref", self.region_ref),
            ("kms_key_ref", self.kms_key_ref),
            ("access_role_ref", self.access_role_ref),
        ):
            _require_ref(value, label)


@dataclass(frozen=True, slots=True)
class RetentionSpec:
    """Provider-neutral retention and destruction intent."""

    days: int
    deletion_protection: bool = True
    purge_on_destroy: bool = False
    archive_destination_ref: str | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.days <= 3_653:
            raise ValueError("retention days must be between 1 and 3653")
        if self.deletion_protection and self.purge_on_destroy:
            raise ValueError("deletion-protected evidence cannot be purged on destroy")
        _require_ref(self.archive_destination_ref, "archive_destination_ref")


@dataclass(frozen=True, slots=True)
class FieldIndexSpec:
    """Fields selected for equality-oriented log search."""

    fields: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _unique(self.fields, "field index")
        if len(self.fields) > 20:
            raise ValueError("a log group may declare at most 20 field indexes")
        if any(not _FIELD_PATTERN.fullmatch(value) for value in self.fields):
            raise ValueError("field indexes must be portable field identifiers")


@dataclass(frozen=True, slots=True)
class DataProtectionSpec:
    """Masking and audit intent for sensitive log data."""

    data_identifiers: tuple[str, ...]
    audit_destination_ref: str
    masking_enabled: bool = True
    unmask_role_ref: str | None = None

    def __post_init__(self) -> None:
        if not self.data_identifiers:
            raise ValueError("data protection requires at least one data identifier")
        _unique(self.data_identifiers, "data identifier")
        if len(self.data_identifiers) > 50:
            raise ValueError("data protection supports at most 50 identifiers")
        for identifier in self.data_identifiers:
            _require_ref(identifier, "data identifier")
        _require_ref(self.audit_destination_ref, "audit_destination_ref")
        _require_ref(self.unmask_role_ref, "unmask_role_ref")
        if not self.masking_enabled and self.unmask_role_ref is not None:
            raise ValueError("an unmask role is meaningless when masking is disabled")


@dataclass(frozen=True, slots=True)
class LogGroupDeploymentSpec:
    """Provisioning intent for one application-owned or managed log group."""

    log_group_id: str
    name_ref: str
    ownership: DestinationOwnership
    storage_class: LogStorageClass
    retention: RetentionSpec
    kms_key_ref: str | None = None
    indexes: FieldIndexSpec = field(default_factory=FieldIndexSpec)
    data_protection: DataProtectionSpec | None = None

    def __post_init__(self) -> None:
        _require_id(self.log_group_id, "log_group_id")
        _require_ref(self.name_ref, "name_ref")
        _require_ref(self.kms_key_ref, "kms_key_ref")
        if self.storage_class is not LogStorageClass.STANDARD and self.indexes.fields:
            raise ValueError("field indexes require the standard log storage class")
        if self.storage_class is LogStorageClass.DELIVERY and self.retention.days > 1:
            raise ValueError("delivery log storage supports at most one day retention")
        if self.ownership is DestinationOwnership.PROVIDER and self.retention.deletion_protection:
            raise ValueError("workload deletion protection cannot own provider-managed logs")


@dataclass(frozen=True, slots=True)
class TransactionSearchDeploymentSpec:
    """Account-level span ingestion and trace-summary indexing intent."""

    enabled: bool
    spans_log_group_ref: str
    recorded_span_ingestion_ratio: float = 1.0
    trace_summary_index_ratio: float = 0.01
    preserve_span_links: bool = True
    require_xray_compatible_trace_ids: bool = True

    def __post_init__(self) -> None:
        _require_ref(self.spans_log_group_ref, "spans_log_group_ref")
        for label, ratio in (
            ("recorded_span_ingestion_ratio", self.recorded_span_ingestion_ratio),
            ("trace_summary_index_ratio", self.trace_summary_index_ratio),
        ):
            if not 0.0 <= ratio <= 1.0:
                raise ValueError(f"{label} must be between 0 and 1")
        if not self.enabled and (
            self.recorded_span_ingestion_ratio != 0.0 or self.trace_summary_index_ratio != 0.0
        ):
            raise ValueError("disabled Transaction Search requires zero ingestion and indexing")


@dataclass(frozen=True, slots=True)
class ApplicationSignalsDeploymentSpec:
    """Service discovery, correlation, and SLO provisioning intent."""

    enabled: bool
    service_refs: tuple[str, ...] = ()
    instrumentation_mode: InstrumentationMode = InstrumentationMode.MANUAL
    service_map_enabled: bool = True
    runtime_metrics_enabled: bool = True
    trace_correlation_enabled: bool = True
    slo_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _unique(self.service_refs, "Application Signals service_ref")
        _unique(self.slo_refs, "Application Signals slo_ref")
        for value in (*self.service_refs, *self.slo_refs):
            _require_ref(value, "Application Signals reference")
        if not self.enabled and (
            self.service_refs
            or self.slo_refs
            or self.service_map_enabled
            or self.runtime_metrics_enabled
            or self.trace_correlation_enabled
        ):
            raise ValueError("disabled Application Signals cannot enable dependent capabilities")


@dataclass(frozen=True, slots=True)
class OamDeploymentSpec:
    """Cross-account observability source/sink linkage intent."""

    enabled: bool
    source_account_ref: str | None = None
    monitoring_account_ref: str | None = None
    sink_ref: str | None = None
    link_ref: str | None = None
    shared_signals: frozenset[TelemetrySignal] = frozenset()

    def __post_init__(self) -> None:
        for label, value in (
            ("source_account_ref", self.source_account_ref),
            ("monitoring_account_ref", self.monitoring_account_ref),
            ("sink_ref", self.sink_ref),
            ("link_ref", self.link_ref),
        ):
            _require_ref(value, label)
        required = (
            self.source_account_ref,
            self.monitoring_account_ref,
            self.sink_ref,
            self.link_ref,
        )
        if self.enabled and (not all(required) or not self.shared_signals):
            raise ValueError("enabled OAM requires source, monitoring, sink, link, and signals")
        if not self.enabled and (any(required) or self.shared_signals):
            raise ValueError("disabled OAM cannot declare links or shared signals")


@dataclass(frozen=True, slots=True)
class SyntheticCanaryDeploymentSpec:
    """Side-effect-free CloudWatch Synthetics canary provisioning intent."""

    canary_id: str
    endpoint_ref: str
    schedule_minutes: int = 5
    vpc_required: bool = True
    side_effect_free: bool = True
    expected_statuses: tuple[int, ...] = (200,)

    def __post_init__(self) -> None:
        _require_id(self.canary_id, "canary_id")
        _require_ref(self.endpoint_ref, "endpoint_ref")
        if not 1 <= self.schedule_minutes <= 60:
            raise ValueError("Synthetics schedule must be between 1 and 60 minutes")
        if not self.side_effect_free:
            raise ValueError("health canaries must be side-effect-free")
        if not self.expected_statuses or len(self.expected_statuses) > 10:
            raise ValueError("Synthetics canaries require 1-10 expected statuses")
        if any(status < 100 or status > 599 for status in self.expected_statuses):
            raise ValueError("Synthetics expected statuses must be valid HTTP codes")


@dataclass(frozen=True, slots=True)
class ServiceLevelObjectiveDeploymentSpec:
    """Concrete Application Signals SLO resource intent."""

    objective_id: str
    service_ref: str
    service_environment: str
    indicator: str
    attainment_goal: float
    operation: str | None = None
    latency_threshold_ms: int | None = None
    statistic: str = "p99"
    period_seconds: int = 60

    def __post_init__(self) -> None:
        _require_id(self.objective_id, "objective_id")
        _require_ref(self.service_ref, "service_ref")
        _require_ref(self.service_environment, "service_environment")
        _require_ref(self.operation, "operation")
        if self.indicator not in {"availability", "latency"}:
            raise ValueError("SLO indicator must be availability or latency")
        if not 0 < self.attainment_goal <= 100:
            raise ValueError("SLO attainment_goal must be between zero and 100")
        if self.indicator == "latency" and self.latency_threshold_ms is None:
            raise ValueError("latency SLOs require latency_threshold_ms")
        if self.indicator == "availability" and self.latency_threshold_ms is not None:
            raise ValueError("availability SLOs cannot set latency_threshold_ms")
        if not _valid_cloudwatch_statistic(self.statistic):
            raise ValueError(
                "SLO statistic must be a standard CloudWatch statistic or p0-p100 percentile"
            )
        if not 60 <= self.period_seconds <= 900:
            raise ValueError("SLO period_seconds must be between 60 and 900")


@dataclass(frozen=True, slots=True)
class CloudTrailHealthDetectionDeploymentSpec:
    """EventBridge/CloudWatch detection for AgentCore control-plane mutations."""

    enabled: bool
    log_group_name: str
    event_names: tuple[str, ...] = ()
    retention_days: int = 30

    def __post_init__(self) -> None:
        _unique(self.event_names, "CloudTrail health event name")
        _require_ref(self.log_group_name, "log_group_name")
        if self.enabled and not self.event_names:
            raise ValueError("enabled CloudTrail health detection requires event names")
        if not self.enabled and self.event_names:
            raise ValueError("disabled CloudTrail health detection cannot declare events")
        if not 1 <= self.retention_days <= 3_653:
            raise ValueError("CloudTrail health log retention must be 1-3653 days")


@dataclass(frozen=True, slots=True)
class CloudTrailAthenaDeploymentSpec:
    """Durable CloudTrail archive and bounded Athena query intent."""

    enabled: bool
    trail_ref: str | None = None
    bucket_ref: str | None = None
    database_ref: str | None = None
    table_ref: str | None = None
    workgroup_ref: str | None = None
    query_results_ref: str | None = None
    kms_key_ref: str | None = None
    management_events: bool = True
    data_event_selectors: tuple[str, ...] = ()
    partition_projection: bool = True

    def __post_init__(self) -> None:
        refs = (
            self.trail_ref,
            self.bucket_ref,
            self.database_ref,
            self.table_ref,
            self.workgroup_ref,
            self.query_results_ref,
        )
        for value in (*refs, self.kms_key_ref):
            _require_ref(value, "CloudTrail/Athena reference")
        _unique(self.data_event_selectors, "CloudTrail data event selector")
        if self.enabled and not all(refs):
            raise ValueError("enabled CloudTrail/Athena requires all archive and query references")
        if not self.enabled and (
            any(refs)
            or self.kms_key_ref is not None
            or self.management_events
            or self.data_event_selectors
        ):
            raise ValueError("disabled CloudTrail/Athena cannot declare dependent capabilities")


@dataclass(frozen=True, slots=True)
class WorkloadEvidenceSpec:
    """Safe identity and execution evidence every workload must emit."""

    required_fields: tuple[str, ...] = (
        "journey_id",
        "principal_ref",
        "workload_ref",
        "runtime_ref",
        "release_ref",
        "trace_id",
    )
    forbidden_fields: tuple[str, ...] = (
        "access_token",
        "authorization",
        "credential",
        "email",
        "raw_principal_id",
    )
    require_purpose_separated_references: bool = True
    require_trace_log_correlation: bool = True
    require_cloud_request_id_correlation: bool = True

    def __post_init__(self) -> None:
        _unique(self.required_fields, "required workload evidence field")
        _unique(self.forbidden_fields, "forbidden workload evidence field")
        if not self.required_fields:
            raise ValueError("workload evidence requires at least one field")
        if set(self.required_fields) & set(self.forbidden_fields):
            raise ValueError("workload evidence fields cannot be both required and forbidden")
        for value in (*self.required_fields, *self.forbidden_fields):
            if not _FIELD_PATTERN.fullmatch(value):
                raise ValueError("workload evidence fields must be portable identifiers")


@dataclass(frozen=True, slots=True)
class ObservabilityDeploymentSpec:
    """Complete but composable deployment plan for one workload."""

    destinations: tuple[TelemetryDestinationSpec, ...] = ()
    log_groups: tuple[LogGroupDeploymentSpec, ...] = ()
    transaction_search: TransactionSearchDeploymentSpec | None = None
    application_signals: ApplicationSignalsDeploymentSpec | None = None
    service_level_objectives: tuple[ServiceLevelObjectiveDeploymentSpec, ...] = ()
    synthetics: tuple[SyntheticCanaryDeploymentSpec, ...] = ()
    oam: OamDeploymentSpec | None = None
    cloudtrail_health: CloudTrailHealthDetectionDeploymentSpec | None = None
    cloudtrail_athena: CloudTrailAthenaDeploymentSpec | None = None
    workload_evidence: WorkloadEvidenceSpec = field(default_factory=WorkloadEvidenceSpec)

    def __post_init__(self) -> None:
        _unique(
            tuple(item.destination_id for item in self.destinations),
            "destination_id",
        )
        _unique(
            tuple(item.log_group_id for item in self.log_groups),
            "log_group_id",
        )
        _unique(
            tuple(item.canary_id for item in self.synthetics),
            "Synthetics canary_id",
        )
        _unique(
            tuple(item.objective_id for item in self.service_level_objectives),
            "Application Signals objective_id",
        )
        if self.service_level_objectives and (
            self.application_signals is None or not self.application_signals.enabled
        ):
            raise ValueError("SLO resources require enabled Application Signals")
        if self.transaction_search is not None and not any(
            TelemetrySignal.TRACES in destination.signals for destination in self.destinations
        ):
            raise ValueError("Transaction Search requires a trace destination")
        if (
            self.cloudtrail_athena is not None
            and self.cloudtrail_athena.enabled
            and not any(
                TelemetrySignal.AUDIT in destination.signals for destination in self.destinations
            )
        ):
            raise ValueError("CloudTrail/Athena requires an audit destination")
