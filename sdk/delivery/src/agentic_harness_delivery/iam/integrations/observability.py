"""Least-privilege IAM integration requirements for observability.

These immutable models describe policy requirements without creating IAM
clients or assuming an application naming scheme.  Resource references are
resolved by the consuming deployment adapter.  Emit, query, audit, and unmask
remain separate roles so a workload can adopt only the capabilities it needs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")


def _require_ref(value: str, label: str) -> None:
    if not value.strip() or len(value) > 512:
        raise ValueError(f"{label} must contain 1-512 characters")


class ObservabilityRolePurpose(StrEnum):
    """Mutually separable observability access profiles."""

    EMIT = "emit"
    QUERY = "query"
    AUDIT = "audit"
    MATERIALIZE = "materialize"
    UNMASK = "unmask"


@dataclass(frozen=True, slots=True)
class ConditionRequirement:
    """One provider policy condition expressed without a document format."""

    operator: str
    key: str
    values: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.operator or not self.key or not self.values:
            raise ValueError("condition operator, key, and values are required")
        if len(self.values) != len(set(self.values)):
            raise ValueError("condition values must be unique")


@dataclass(frozen=True, slots=True)
class PolicyStatementRequirement:
    """Actions, resources, and conditions for one least-privilege statement."""

    statement_id: str
    actions: tuple[str, ...]
    resource_refs: tuple[str, ...]
    conditions: tuple[ConditionRequirement, ...] = ()
    resource_scope_exception: str | None = None

    def __post_init__(self) -> None:
        if not _ID_PATTERN.fullmatch(self.statement_id):
            raise ValueError("statement_id must be a portable lowercase identifier")
        if not self.actions or len(self.actions) != len(set(self.actions)):
            raise ValueError("statement actions must be non-empty and unique")
        if not self.resource_refs or len(self.resource_refs) != len(set(self.resource_refs)):
            raise ValueError("statement resource_refs must be non-empty and unique")
        for action in self.actions:
            if ":" not in action or action == "*":
                raise ValueError("policy actions must be explicit service actions")
        for reference in self.resource_refs:
            _require_ref(reference, "resource_ref")
        if "*" in self.resource_refs and not self.resource_scope_exception:
            raise ValueError("wildcard resources require a documented service limitation")


@dataclass(frozen=True, slots=True)
class WorkloadEvidenceRequirement:
    """Identity evidence required from an assumed workload role."""

    require_source_identity: bool = True
    required_session_tag_keys: tuple[str, ...] = (
        "agentic:workload_ref",
        "agentic:release_ref",
        "agentic:environment",
        "agentic:security_domain",
    )
    transitive_session_tag_keys: tuple[str, ...] = (
        "agentic:workload_ref",
        "agentic:release_ref",
        "agentic:environment",
        "agentic:security_domain",
    )
    forbidden_session_tag_keys: tuple[str, ...] = (
        "access_token",
        "authorization",
        "email",
        "principal_id",
    )

    def __post_init__(self) -> None:
        for label, values in (
            ("required session tag", self.required_session_tag_keys),
            ("transitive session tag", self.transitive_session_tag_keys),
            ("forbidden session tag", self.forbidden_session_tag_keys),
        ):
            if len(values) != len(set(values)):
                raise ValueError(f"{label} keys must be unique")
        if not set(self.transitive_session_tag_keys) <= set(self.required_session_tag_keys):
            raise ValueError("transitive session tags must also be required session tags")
        if set(self.required_session_tag_keys) & set(self.forbidden_session_tag_keys):
            raise ValueError("required and forbidden session tags must not overlap")


@dataclass(frozen=True, slots=True)
class ObservabilityRoleRequirement:
    """One independently assumable observability role profile."""

    role_id: str
    purpose: ObservabilityRolePurpose
    trust_principal_ref: str
    statements: tuple[PolicyStatementRequirement, ...]
    workload_evidence: WorkloadEvidenceRequirement
    separate_role_required: bool = True
    requires_approval: bool = False
    maximum_session_seconds: int | None = None

    def __post_init__(self) -> None:
        if not _ID_PATTERN.fullmatch(self.role_id):
            raise ValueError("role_id must be a portable lowercase identifier")
        _require_ref(self.trust_principal_ref, "trust_principal_ref")
        if not self.statements:
            raise ValueError("observability role requires at least one statement")
        if self.maximum_session_seconds is not None and not (
            900 <= self.maximum_session_seconds <= 43_200
        ):
            raise ValueError("maximum_session_seconds must be between 900 and 43200")
        if self.purpose is ObservabilityRolePurpose.UNMASK and (
            not self.separate_role_required or not self.requires_approval
        ):
            raise ValueError("unmask must be a separate, approval-gated role")
        actions = {action for statement in self.statements for action in statement.actions}
        if self.purpose is not ObservabilityRolePurpose.UNMASK and "logs:Unmask" in actions:
            raise ValueError("logs:Unmask belongs only in the unmask role")


@dataclass(frozen=True, slots=True)
class ObservabilityAccessPlan:
    """A composable set of independently assumable role requirements."""

    roles: tuple[ObservabilityRoleRequirement, ...]

    def __post_init__(self) -> None:
        if not self.roles:
            raise ValueError("observability access plan requires at least one role")
        role_ids = tuple(role.role_id for role in self.roles)
        purposes = tuple(role.purpose for role in self.roles)
        if len(role_ids) != len(set(role_ids)):
            raise ValueError("observability role_id values must be unique")
        if len(purposes) != len(set(purposes)):
            raise ValueError("observability role purposes must be unique")


def emit_role_requirement(
    *,
    trust_principal_ref: str,
    log_group_refs: tuple[str, ...],
    metric_namespaces: tuple[str, ...] = (),
    include_traces: bool = True,
    workload_evidence: WorkloadEvidenceRequirement | None = None,
) -> ObservabilityRoleRequirement:
    """Build a write-only telemetry role without query or unmask access."""

    if not log_group_refs:
        raise ValueError("emit role requires at least one log group")
    statements = [
        PolicyStatementRequirement(
            statement_id="emit.logs",
            actions=("logs:CreateLogStream", "logs:PutLogEvents"),
            resource_refs=log_group_refs,
        )
    ]
    if include_traces:
        statements.append(
            PolicyStatementRequirement(
                statement_id="emit.traces",
                actions=("xray:PutTelemetryRecords", "xray:PutTraceSegments"),
                resource_refs=("*",),
                resource_scope_exception=(
                    "AWS X-Ray telemetry write APIs do not support resource-level scoping"
                ),
            )
        )
    if metric_namespaces:
        statements.append(
            PolicyStatementRequirement(
                statement_id="emit.metrics",
                actions=("cloudwatch:PutMetricData",),
                resource_refs=("*",),
                conditions=(
                    ConditionRequirement(
                        operator="StringEquals",
                        key="cloudwatch:namespace",
                        values=metric_namespaces,
                    ),
                ),
                resource_scope_exception=(
                    "CloudWatch PutMetricData uses namespace conditions instead of resource ARNs"
                ),
            )
        )
    return ObservabilityRoleRequirement(
        role_id="observability.emit",
        purpose=ObservabilityRolePurpose.EMIT,
        trust_principal_ref=trust_principal_ref,
        statements=tuple(statements),
        workload_evidence=workload_evidence or WorkloadEvidenceRequirement(),
    )


def monitoring_materializer_role_requirement(
    *,
    trust_principal_ref: str,
    spans_log_group_ref: str,
    alarm_refs: tuple[str, ...],
    dashboard_refs: tuple[str, ...],
    owned_log_group_refs: tuple[str, ...] = (),
    workload_evidence: WorkloadEvidenceRequirement | None = None,
) -> ObservabilityRoleRequirement:
    """Describe delivery-only permissions that materialize monitoring controls.

    The span metric filter belongs on AgentCore Transaction Search's
    ``aws/spans`` log group. Alarm/dashboard mutation remains with the same
    delivery principal; runtime emit roles must not receive these controls.
    """

    if not alarm_refs or not dashboard_refs:
        raise ValueError("monitoring materialization requires alarm and dashboard refs")
    statements = [
        PolicyStatementRequirement(
            statement_id="materialize.span_metric_filter",
            actions=(
                "logs:DeleteMetricFilter",
                "logs:DescribeMetricFilters",
                "logs:PutMetricFilter",
            ),
            resource_refs=(spans_log_group_ref,),
        ),
        PolicyStatementRequirement(
            statement_id="materialize.discover_span_log_group",
            actions=("logs:DescribeLogGroups",),
            resource_refs=("*",),
            resource_scope_exception=(
                "CloudWatch Logs DescribeLogGroups does not support resource-level scoping"
            ),
        ),
        PolicyStatementRequirement(
            statement_id="materialize.alarms",
            actions=(
                "cloudwatch:DeleteAlarms",
                "cloudwatch:PutMetricAlarm",
            ),
            resource_refs=alarm_refs,
        ),
        PolicyStatementRequirement(
            statement_id="materialize.dashboards",
            actions=(
                "cloudwatch:DeleteDashboards",
                "cloudwatch:GetDashboard",
                "cloudwatch:PutDashboard",
            ),
            resource_refs=dashboard_refs,
        ),
        PolicyStatementRequirement(
            statement_id="materialize.describe_alarms",
            actions=("cloudwatch:DescribeAlarms",),
            resource_refs=("*",),
            resource_scope_exception=(
                "CloudWatch DescribeAlarms does not support resource-level scoping"
            ),
        ),
    ]
    if owned_log_group_refs:
        statements.append(
            PolicyStatementRequirement(
                statement_id="materialize.owned_log_group_teardown",
                actions=("logs:DeleteLogGroup",),
                resource_refs=owned_log_group_refs,
            )
        )
    return ObservabilityRoleRequirement(
        role_id="observability.materialize",
        purpose=ObservabilityRolePurpose.MATERIALIZE,
        trust_principal_ref=trust_principal_ref,
        statements=tuple(statements),
        workload_evidence=workload_evidence or WorkloadEvidenceRequirement(),
    )


def query_role_requirement(
    *,
    trust_principal_ref: str,
    log_group_refs: tuple[str, ...],
    include_traces: bool = True,
    include_metrics: bool = True,
    include_application_signals: bool = False,
    application_signals_slo_refs: tuple[str, ...] = (),
    oam_sink_refs: tuple[str, ...] = (),
    include_oam_discovery: bool = False,
    workload_evidence: WorkloadEvidenceRequirement | None = None,
) -> ObservabilityRoleRequirement:
    """Build a read/query role without audit archive or unmask access."""

    if not log_group_refs:
        raise ValueError("query role requires at least one log group")
    statements = [
        PolicyStatementRequirement(
            statement_id="query.logs.start",
            actions=("logs:StartQuery",),
            resource_refs=log_group_refs,
        ),
        PolicyStatementRequirement(
            statement_id="query.logs.results",
            actions=("logs:GetQueryResults", "logs:StopQuery"),
            resource_refs=("*",),
            resource_scope_exception=(
                "Logs Insights query-result APIs are addressed by query ID, not resource ARN"
            ),
        ),
    ]
    if include_traces:
        statements.append(
            PolicyStatementRequirement(
                statement_id="query.traces",
                actions=(
                    "xray:BatchGetTraces",
                    "xray:GetServiceGraph",
                    "xray:GetTraceSummaries",
                ),
                resource_refs=("*",),
                resource_scope_exception="AWS X-Ray read APIs do not support resource-level scoping",
            )
        )
    if include_metrics:
        statements.append(
            PolicyStatementRequirement(
                statement_id="query.metrics",
                actions=("cloudwatch:GetMetricData", "cloudwatch:ListMetrics"),
                resource_refs=("*",),
                resource_scope_exception=(
                    "CloudWatch metric read APIs do not support resource-level scoping"
                ),
            )
        )
    if include_application_signals:
        statements.append(
            PolicyStatementRequirement(
                statement_id="query.application-signals.services",
                actions=(
                    "application-signals:GetService",
                    "application-signals:ListServiceDependencies",
                    "application-signals:ListServiceOperations",
                    "application-signals:ListServices",
                ),
                resource_refs=("*",),
                resource_scope_exception=(
                    "Application Signals discovery APIs require account/region read scope"
                ),
            )
        )
        if application_signals_slo_refs:
            statements.append(
                PolicyStatementRequirement(
                    statement_id="query.application-signals.slos",
                    actions=(
                        "application-signals:BatchGetServiceLevelObjectiveBudgetReport",
                        "application-signals:GetServiceLevelObjective",
                    ),
                    resource_refs=application_signals_slo_refs,
                )
            )
        statements.append(
            PolicyStatementRequirement(
                statement_id="query.application-signals.slo-list",
                actions=("application-signals:ListServiceLevelObjectives",),
                resource_refs=("*",),
                resource_scope_exception=(
                    "Application Signals SLO listing requires account/region read scope"
                ),
            )
        )
    if oam_sink_refs:
        statements.append(
            PolicyStatementRequirement(
                statement_id="query.oam.links",
                actions=("oam:ListAttachedLinks",),
                resource_refs=oam_sink_refs,
            )
        )
    if include_oam_discovery:
        statements.append(
            PolicyStatementRequirement(
                statement_id="query.oam.discovery",
                actions=("oam:ListSinks",),
                resource_refs=("*",),
                resource_scope_exception="OAM sink discovery requires wildcard resource scope",
            )
        )
    return ObservabilityRoleRequirement(
        role_id="observability.query",
        purpose=ObservabilityRolePurpose.QUERY,
        trust_principal_ref=trust_principal_ref,
        statements=tuple(statements),
        workload_evidence=workload_evidence or WorkloadEvidenceRequirement(),
    )


def audit_role_requirement(
    *,
    trust_principal_ref: str,
    trail_bucket_ref: str,
    trail_object_ref: str,
    athena_workgroup_ref: str,
    query_results_bucket_ref: str,
    query_results_object_ref: str,
    glue_catalog_refs: tuple[str, ...],
    kms_key_refs: tuple[str, ...] = (),
    workload_evidence: WorkloadEvidenceRequirement | None = None,
) -> ObservabilityRoleRequirement:
    """Build a bounded CloudTrail S3/Athena audit investigation role."""

    statements = [
        PolicyStatementRequirement(
            statement_id="audit.archive.list",
            actions=("s3:GetBucketLocation", "s3:ListBucket"),
            resource_refs=(trail_bucket_ref,),
        ),
        PolicyStatementRequirement(
            statement_id="audit.archive.read",
            actions=("s3:GetObject",),
            resource_refs=(trail_object_ref,),
        ),
        PolicyStatementRequirement(
            statement_id="audit.athena",
            actions=(
                "athena:GetQueryExecution",
                "athena:GetQueryResults",
                "athena:StartQueryExecution",
                "athena:StopQueryExecution",
            ),
            resource_refs=(athena_workgroup_ref,),
        ),
        PolicyStatementRequirement(
            statement_id="audit.results.list",
            actions=("s3:GetBucketLocation", "s3:ListBucket"),
            resource_refs=(query_results_bucket_ref,),
        ),
        PolicyStatementRequirement(
            statement_id="audit.results.objects",
            actions=("s3:AbortMultipartUpload", "s3:GetObject", "s3:PutObject"),
            resource_refs=(query_results_object_ref,),
        ),
        PolicyStatementRequirement(
            statement_id="audit.catalog",
            actions=(
                "glue:GetDatabase",
                "glue:GetDatabases",
                "glue:GetPartition",
                "glue:GetPartitions",
                "glue:GetTable",
                "glue:GetTables",
            ),
            resource_refs=glue_catalog_refs,
        ),
    ]
    if kms_key_refs:
        statements.append(
            PolicyStatementRequirement(
                statement_id="audit.decrypt",
                actions=("kms:Decrypt", "kms:DescribeKey"),
                resource_refs=kms_key_refs,
                conditions=(
                    ConditionRequirement(
                        operator="StringEquals",
                        key="kms:ViaService",
                        values=("athena.${region}.amazonaws.com", "s3.${region}.amazonaws.com"),
                    ),
                ),
            )
        )
    return ObservabilityRoleRequirement(
        role_id="observability.audit",
        purpose=ObservabilityRolePurpose.AUDIT,
        trust_principal_ref=trust_principal_ref,
        statements=tuple(statements),
        workload_evidence=workload_evidence or WorkloadEvidenceRequirement(),
    )


def unmask_role_requirement(
    *,
    trust_principal_ref: str,
    log_group_refs: tuple[str, ...],
    maximum_session_seconds: int = 900,
    workload_evidence: WorkloadEvidenceRequirement | None = None,
) -> ObservabilityRoleRequirement:
    """Build an approval-gated break-glass role containing only unmask access."""

    if not log_group_refs:
        raise ValueError("unmask role requires at least one log group")
    return ObservabilityRoleRequirement(
        role_id="observability.unmask",
        purpose=ObservabilityRolePurpose.UNMASK,
        trust_principal_ref=trust_principal_ref,
        statements=(
            PolicyStatementRequirement(
                statement_id="unmask.logs",
                actions=("logs:Unmask",),
                resource_refs=log_group_refs,
            ),
        ),
        workload_evidence=workload_evidence or WorkloadEvidenceRequirement(),
        separate_role_required=True,
        requires_approval=True,
        maximum_session_seconds=maximum_session_seconds,
    )
