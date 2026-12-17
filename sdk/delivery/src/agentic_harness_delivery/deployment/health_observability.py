"""CloudFormation materialization for reusable health observability intents."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from agentic_harness_delivery.deployment.cloudformation import (
    CloudFormationDeployer,
    StackDeployResult,
)
from agentic_harness_delivery.deployment.observability import (
    OamDeploymentSpec,
    ObservabilityDeploymentSpec,
    TelemetrySignal,
)

_LOGICAL_PART = re.compile(r"[^A-Za-z0-9]+")
_ACCOUNT_REF = re.compile(r"^aws-account://(?P<account>[0-9]{12})$")
_OAM_SINK_ARN = re.compile(
    r"^arn:(?:aws|aws-us-gov|aws-cn):oam:"
    r"(?P<region>[a-z0-9-]+):(?P<account>[0-9]{12}):sink/(?P<sink_id>[^/]+)$"
)
_FILTERABLE_OAM_SIGNALS = frozenset(
    {
        TelemetrySignal.LOGS,
        TelemetrySignal.METRICS,
    }
)


@dataclass(frozen=True, slots=True)
class FilteredOamDeploymentSpec(OamDeploymentSpec):
    """Deployment-owned AWS OAM projection with explicit resource filters."""

    source_region: str | None = None
    metric_namespaces: tuple[str, ...] = ()
    log_group_names: tuple[str, ...] = ()
    filtering_required: bool = True

    def __post_init__(self) -> None:
        OamDeploymentSpec.__post_init__(self)
        if not self.enabled:
            if self.source_region is not None or self.metric_namespaces or self.log_group_names:
                raise ValueError("disabled filtered OAM cannot declare AWS coordinates")
            return
        if not self.source_region:
            raise ValueError("enabled filtered OAM requires the exact source Region")
        _account_id(self.source_account_ref, "source_account_ref")
        monitoring_account = _account_id(
            self.monitoring_account_ref,
            "monitoring_account_ref",
        )
        sink_match = _OAM_SINK_ARN.fullmatch(self.sink_ref or "")
        if sink_match is None:
            raise ValueError("sink_ref must be an exact regional AWS OAM sink ARN")
        if sink_match.group("account") != monitoring_account:
            raise ValueError("OAM sink account must match monitoring_account_ref")
        if sink_match.group("region") != self.source_region:
            raise ValueError("OAM sink Region must match source_region")
        _validate_filter_values(self.metric_namespaces, "metric namespace")
        _validate_filter_values(self.log_group_names, "log group")
        if self.metric_namespaces and TelemetrySignal.METRICS not in self.shared_signals:
            raise ValueError("metric filters require metrics to be shared")
        if self.log_group_names and TelemetrySignal.LOGS not in self.shared_signals:
            raise ValueError("log-group filters require logs to be shared")
        if self.filtering_required:
            unsupported = self.shared_signals - _FILTERABLE_OAM_SIGNALS
            if unsupported:
                values = ", ".join(sorted(signal.value for signal in unsupported))
                raise ValueError(
                    f"required OAM filtering is unsupported for shared signals: {values}"
                )
            if TelemetrySignal.METRICS in self.shared_signals and not self.metric_namespaces:
                raise ValueError("required OAM metric sharing needs explicit metric namespaces")
            if TelemetrySignal.LOGS in self.shared_signals and not self.log_group_names:
                raise ValueError("required OAM log sharing needs explicit log groups")


@dataclass(frozen=True, slots=True)
class HealthObservabilityMaterializationContext:
    """Deployment-owned AWS coordinates for one application health plan."""

    application_name: str
    environment: str
    region: str
    account_id: str | None = None
    endpoint_values: dict[str, str] = field(default_factory=dict)
    artifact_bucket_name: str | None = None
    artifact_kms_key_arn: str | None = None
    canary_permissions_boundary_arn: str | None = None
    subnet_ids: tuple[str, ...] = ()
    security_group_ids: tuple[str, ...] = ()
    synthetics_runtime_version: str = "syn-nodejs-puppeteer-17.0"
    require_complete: bool = True

    def __post_init__(self) -> None:
        if not self.application_name or not self.environment or not self.region:
            raise ValueError("application_name, environment, and region are required")
        if self.account_id is not None and not (
            len(self.account_id) == 12 and self.account_id.isdigit()
        ):
            raise ValueError("health materialization account_id must be a 12-digit AWS account")
        if not self.synthetics_runtime_version.startswith("syn-nodejs-"):
            raise ValueError("health Synthetics requires a pinned Node.js runtime version")
        if self.canary_permissions_boundary_arn and not (
            self.canary_permissions_boundary_arn.startswith("arn:")
            and ":iam::" in self.canary_permissions_boundary_arn
            and ":policy/" in self.canary_permissions_boundary_arn
        ):
            raise ValueError("health canary permissions boundary must be an IAM policy ARN")


class HealthObservabilityMaterializer:
    """Render and deploy Application Signals, Synthetics, OAM, and audit controls."""

    def __init__(
        self,
        region: str,
        *,
        stack_name: str,
        deployer: CloudFormationDeployer | None = None,
        execution_role_arn: str | None = None,
    ) -> None:
        self._region = region
        self._stack_name = stack_name
        self._deployer = deployer or CloudFormationDeployer(
            region,
            default_capabilities=("CAPABILITY_NAMED_IAM",),
            default_tags={"owner": "agentic-deployment", "capability": "health"},
            role_arn=execution_role_arn,
        )

    def deploy(
        self,
        plan: ObservabilityDeploymentSpec,
        context: HealthObservabilityMaterializationContext,
    ) -> StackDeployResult:
        """Materialize the plan or fail before AWS when required intent is unresolved."""

        if context.region != self._region:
            raise ValueError("health observability context Region must match the deployment client")
        template = self.render_template(plan, context)
        return self._deployer.deploy(
            self._stack_name,
            template_body=json.dumps(template, sort_keys=True),
            capabilities=("CAPABILITY_NAMED_IAM",),
        )

    @staticmethod
    def render_template(
        plan: ObservabilityDeploymentSpec,
        context: HealthObservabilityMaterializationContext,
    ) -> dict[str, Any]:
        """Render deterministic CloudFormation without application imports."""

        resources: dict[str, Any] = {}
        outputs: dict[str, Any] = {}
        deferred: list[str] = []

        application_signals = plan.application_signals
        if application_signals is not None and application_signals.enabled:
            if not plan.service_level_objectives:
                raise ValueError(
                    "enabled Application Signals health intent requires concrete SLO resources"
                )
            for slo in plan.service_level_objectives:
                logical_id = _logical_id("HealthSlo", slo.objective_id)
                metric: dict[str, Any] = {
                    "KeyAttributes": {
                        "Type": "Service",
                        "Name": slo.service_ref,
                        "Environment": slo.service_environment,
                    },
                    "MetricType": slo.indicator.upper(),
                }
                if slo.operation:
                    metric["OperationName"] = slo.operation
                if slo.indicator == "latency":
                    metric["Statistic"] = slo.statistic
                metric["PeriodSeconds"] = slo.period_seconds
                threshold = 1 if slo.indicator == "availability" else slo.latency_threshold_ms
                comparison = "LessThanOrEqualTo"
                resources[logical_id] = {
                    "Type": "AWS::ApplicationSignals::ServiceLevelObjective",
                    "Properties": {
                        "Name": slo.objective_id,
                        "Description": (
                            f"{context.application_name} {slo.indicator} health objective"
                        ),
                        "Goal": {
                            "AttainmentGoal": slo.attainment_goal,
                            "Interval": {
                                "RollingInterval": {
                                    "Duration": 28,
                                    "DurationUnit": "DAY",
                                }
                            },
                        },
                        "Sli": {
                            "ComparisonOperator": comparison,
                            "MetricThreshold": threshold,
                            "SliMetric": metric,
                        },
                        "Tags": [
                            {"Key": "application", "Value": context.application_name},
                            {"Key": "environment", "Value": context.environment},
                            {"Key": "owner", "Value": "agentic-deployment"},
                        ],
                    },
                }

        resolved_canaries: list[tuple[Any, str]] = []
        for canary in plan.synthetics:
            endpoint = context.endpoint_values.get(canary.endpoint_ref)
            if not endpoint:
                deferred.append(canary.canary_id)
                continue
            parsed = urlparse(endpoint)
            if parsed.scheme != "https" or not parsed.netloc:
                raise ValueError(
                    f"Synthetics endpoint {canary.endpoint_ref!r} must resolve to HTTPS"
                )
            if canary.vpc_required and (not context.subnet_ids or not context.security_group_ids):
                raise ValueError(f"Synthetics canary {canary.canary_id!r} requires VPC coordinates")
            resolved_canaries.append((canary, endpoint))
        if deferred and context.require_complete:
            raise ValueError(
                "enabled Synthetics intents lack endpoint materialization: "
                + ", ".join(sorted(deferred))
            )
        if resolved_canaries and (
            not context.artifact_bucket_name or not context.artifact_kms_key_arn
        ):
            raise ValueError(
                "Synthetics materialization requires an artifact bucket and exact KMS key"
            )
        if resolved_canaries and not context.canary_permissions_boundary_arn:
            raise ValueError(
                "Synthetics materialization requires a dedicated canary permissions boundary"
            )
        if resolved_canaries:
            resources["HealthCanaryRole"] = _canary_role(
                context,
                vpc_required=any(canary.vpc_required for canary, _ in resolved_canaries),
            )
            for canary, endpoint in resolved_canaries:
                logical_id = _logical_id("HealthCanary", canary.canary_id)
                properties: dict[str, Any] = {
                    "Name": canary.canary_id,
                    "ArtifactS3Location": (
                        f"s3://{context.artifact_bucket_name}/health-synthetics/"
                    ),
                    "ArtifactConfig": {
                        "S3Encryption": {
                            "EncryptionMode": "SSE_KMS",
                            "KmsKeyArn": context.artifact_kms_key_arn,
                        }
                    },
                    "Code": {
                        "Handler": "index.handler",
                        "Script": _canary_script(),
                    },
                    "ExecutionRoleArn": {"Fn::GetAtt": ["HealthCanaryRole", "Arn"]},
                    "RuntimeVersion": context.synthetics_runtime_version,
                    "RunConfig": {
                        "ActiveTracing": True,
                        "TimeoutInSeconds": 60,
                        "EnvironmentVariables": {
                            "TARGET_URL": endpoint,
                            "EXPECTED_STATUSES": ",".join(
                                str(status) for status in canary.expected_statuses
                            ),
                        },
                    },
                    "Schedule": {
                        "Expression": (
                            "rate(1 minute)"
                            if canary.schedule_minutes == 1
                            else f"rate({canary.schedule_minutes} minutes)"
                        ),
                        "DurationInSeconds": "0",
                    },
                    "StartCanaryAfterCreation": True,
                    "SuccessRetentionPeriod": 31,
                    "FailureRetentionPeriod": 31,
                    "ProvisionedResourceCleanup": "AUTOMATIC",
                    "Tags": [
                        {"Key": "application", "Value": context.application_name},
                        {"Key": "environment", "Value": context.environment},
                        {"Key": "owner", "Value": "agentic-deployment"},
                    ],
                }
                if canary.vpc_required:
                    properties["VPCConfig"] = {
                        "SubnetIds": list(context.subnet_ids),
                        "SecurityGroupIds": list(context.security_group_ids),
                    }
                resources[logical_id] = {
                    "Type": "AWS::Synthetics::Canary",
                    "Properties": properties,
                }

        if plan.oam is not None and plan.oam.enabled:
            if not isinstance(plan.oam, FilteredOamDeploymentSpec):
                raise ValueError("Health OAM materialization requires explicit filter intent")
            _validate_oam_coordinates(plan.oam, context)
            link_configuration = _oam_link_configuration(plan.oam)
            resources["HealthOamLink"] = {
                "Type": "AWS::Oam::Link",
                "Properties": {
                    "LabelTemplate": "$AccountName",
                    "LinkConfiguration": link_configuration,
                    "ResourceTypes": _oam_resource_types(plan.oam.shared_signals),
                    "SinkIdentifier": plan.oam.sink_ref,
                    "Tags": {
                        "application": context.application_name,
                        "environment": context.environment,
                        "owner": "agentic-deployment",
                    },
                },
            }

        if plan.cloudtrail_health is not None and plan.cloudtrail_health.enabled:
            resources.update(_cloudtrail_health_resources(plan, context))

        outputs.update(
            {
                "ApplicationSignalsSloCount": {"Value": str(len(plan.service_level_objectives))},
                "SyntheticCanaryCount": {"Value": str(len(resolved_canaries))},
                "DeferredSyntheticCanaryCount": {"Value": str(len(deferred))},
                "MaterializationComplete": {"Value": "false" if deferred else "true"},
                "OamLinkMaterialized": {
                    "Value": "true" if plan.oam is not None and plan.oam.enabled else "false"
                },
                "CloudTrailHealthMaterialized": {
                    "Value": (
                        "true"
                        if plan.cloudtrail_health is not None and plan.cloudtrail_health.enabled
                        else "false"
                    )
                },
            }
        )
        return {
            "AWSTemplateFormatVersion": "2010-09-09",
            "Description": (
                "Deployment-owned materialization of reusable health observability intent."
            ),
            "Resources": resources,
            "Outputs": outputs,
        }


def _logical_id(prefix: str, value: str) -> str:
    parts = [part for part in _LOGICAL_PART.split(value) if part]
    return prefix + "".join(part[:1].upper() + part[1:] for part in parts)


def _account_id(value: str | None, label: str) -> str:
    match = _ACCOUNT_REF.fullmatch(value or "")
    if match is None:
        raise ValueError(f"{label} must be an exact aws-account:// reference")
    return match.group("account")


def _validate_filter_values(values: tuple[str, ...], label: str) -> None:
    if len(values) != len(set(values)):
        raise ValueError(f"OAM {label} filters must be unique")
    if len(values) > 50:
        raise ValueError(f"OAM {label} filters are limited to 50 values")
    if any(not value or len(value) > 512 for value in values):
        raise ValueError(f"OAM {label} filters must contain 1-512 characters")
    if any("'" in value or "\n" in value or "\r" in value for value in values):
        raise ValueError(f"OAM {label} filters cannot contain quotes or line breaks")


def _validate_oam_coordinates(
    spec: FilteredOamDeploymentSpec,
    context: HealthObservabilityMaterializationContext,
) -> None:
    source_account = _account_id(spec.source_account_ref, "source_account_ref")
    if context.account_id is None:
        raise ValueError("OAM materialization requires the actual deployment AWS account")
    if source_account != context.account_id:
        raise ValueError("OAM source account must match the actual deployment AWS account")
    monitoring_account = _account_id(
        spec.monitoring_account_ref,
        "monitoring_account_ref",
    )
    sink_match = _OAM_SINK_ARN.fullmatch(spec.sink_ref or "")
    if sink_match is None:
        raise ValueError("sink_ref must be an exact regional AWS OAM sink ARN")
    if sink_match.group("account") != monitoring_account:
        raise ValueError("OAM sink account must match monitoring_account_ref")
    if spec.source_region != context.region:
        raise ValueError("OAM source Region must match the materialization Region")
    if sink_match.group("region") != context.region:
        raise ValueError("OAM sink Region must match the materialization Region")


def _oam_link_configuration(spec: FilteredOamDeploymentSpec) -> dict[str, Any]:
    configuration: dict[str, Any] = {}
    if spec.log_group_names:
        configuration["LogGroupConfiguration"] = {
            "Filter": _exact_filter("LogGroupName", spec.log_group_names)
        }
    if spec.metric_namespaces:
        configuration["MetricConfiguration"] = {
            "Filter": _exact_filter("Namespace", spec.metric_namespaces)
        }
    if spec.filtering_required and not configuration:
        raise ValueError("required OAM filtering cannot render an empty LinkConfiguration")
    return configuration


def _exact_filter(field_name: str, values: tuple[str, ...]) -> str:
    _validate_filter_values(values, field_name)
    rendered = (
        f"{field_name} = '{values[0]}'"
        if len(values) == 1
        else f"{field_name} IN ({', '.join(repr(value) for value in values)})"
    )
    if len(rendered) > 2_000:
        raise ValueError(f"OAM {field_name} filter exceeds the AWS 2000-character limit")
    return rendered


def _canary_role(
    context: HealthObservabilityMaterializationContext,
    *,
    vpc_required: bool,
) -> dict[str, Any]:
    bucket_arn = {"Fn::Sub": f"arn:${{AWS::Partition}}:s3:::{context.artifact_bucket_name}"}
    object_arn = {
        "Fn::Sub": (
            f"arn:${{AWS::Partition}}:s3:::{context.artifact_bucket_name}/health-synthetics/*"
        )
    }
    statements: list[dict[str, Any]] = [
        {
            "Effect": "Allow",
            "Action": ["s3:ListAllMyBuckets"],
            "Resource": "*",
        },
        {
            "Effect": "Allow",
            "Action": ["s3:GetBucketLocation"],
            "Resource": bucket_arn,
        },
        {
            "Effect": "Allow",
            "Action": ["s3:GetObject", "s3:PutObject"],
            "Resource": object_arn,
        },
        {
            "Effect": "Allow",
            "Action": [
                "kms:GenerateDataKey",
                "kms:Decrypt",
                "kms:DescribeKey",
            ],
            "Resource": context.artifact_kms_key_arn,
            "Condition": {
                "StringEquals": {
                    "kms:CallerAccount": {"Ref": "AWS::AccountId"},
                    "kms:ViaService": {"Fn::Sub": "s3.${AWS::Region}.amazonaws.com"},
                },
                "StringLike": {
                    "kms:EncryptionContext:aws:s3:arn": [
                        bucket_arn,
                        object_arn,
                    ]
                },
            },
        },
        {
            "Effect": "Allow",
            "Action": [
                "logs:CreateLogGroup",
                "logs:CreateLogStream",
                "logs:PutLogEvents",
                "xray:PutTraceSegments",
                "xray:PutTelemetryRecords",
            ],
            "Resource": "*",
        },
        {
            "Effect": "Allow",
            "Action": "cloudwatch:PutMetricData",
            "Resource": "*",
            "Condition": {"StringEquals": {"cloudwatch:namespace": "CloudWatchSynthetics"}},
        },
    ]
    if vpc_required:
        statements.append(
            {
                "Effect": "Allow",
                "Action": [
                    "ec2:CreateNetworkInterface",
                    "ec2:DescribeNetworkInterfaces",
                    "ec2:DeleteNetworkInterface",
                    "ec2:AssignPrivateIpAddresses",
                    "ec2:UnassignPrivateIpAddresses",
                ],
                "Resource": "*",
            }
        )
    return {
        "Type": "AWS::IAM::Role",
        "Properties": {
            "PermissionsBoundary": context.canary_permissions_boundary_arn,
            "AssumeRolePolicyDocument": {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Principal": {"Service": "lambda.amazonaws.com"},
                        "Action": "sts:AssumeRole",
                    }
                ],
            },
            "Policies": [
                {
                    "PolicyName": "health-synthetics",
                    "PolicyDocument": {
                        "Version": "2012-10-17",
                        "Statement": statements,
                    },
                }
            ],
            "Tags": [
                {"Key": "application", "Value": context.application_name},
                {"Key": "environment", "Value": context.environment},
                {"Key": "owner", "Value": "agentic-deployment"},
            ],
        },
    }


def _canary_script() -> str:
    return """
const synthetics = require('@aws/synthetics-puppeteer');
const log = require('@aws/synthetics-logger');
exports.handler = async () => {
  const target = new URL(process.env.TARGET_URL);
  const expected = new Set(
    process.env.EXPECTED_STATUSES.split(',').map(value => Number(value))
  );
  const request = {
    hostname: target.hostname,
    method: 'GET',
    path: `${target.pathname}${target.search}`,
    port: target.port || 443,
    protocol: 'https:',
  };
  const validate = async response => {
    if (!expected.has(response.statusCode)) {
      log.error(`unexpected status ${response.statusCode}`);
      throw new Error('health endpoint returned an unexpected status');
    }
  };
  await synthetics.executeHttpStep('health', request, validate);
};
""".strip()


def _oam_resource_types(signals: frozenset[TelemetrySignal]) -> list[str]:
    values: set[str] = set()
    if TelemetrySignal.METRICS in signals:
        values.add("AWS::CloudWatch::Metric")
    if TelemetrySignal.LOGS in signals or TelemetrySignal.AUDIT in signals:
        values.add("AWS::Logs::LogGroup")
    if TelemetrySignal.TRACES in signals:
        values.add("AWS::XRay::Trace")
    if TelemetrySignal.APPLICATION_SIGNALS in signals:
        values.update(
            {
                "AWS::ApplicationSignals::Service",
                "AWS::ApplicationSignals::ServiceLevelObjective",
            }
        )
    if not values:
        raise ValueError("enabled OAM health intent requires shareable telemetry signals")
    return sorted(values)


def _cloudtrail_health_resources(
    plan: ObservabilityDeploymentSpec,
    context: HealthObservabilityMaterializationContext,
) -> dict[str, Any]:
    detection = plan.cloudtrail_health
    assert detection is not None
    log_group_arn = {"Fn::GetAtt": ["HealthCloudTrailLogGroup", "Arn"]}
    return {
        "HealthCloudTrailLogGroup": {
            "Type": "AWS::Logs::LogGroup",
            "Properties": {
                "LogGroupName": detection.log_group_name,
                "RetentionInDays": detection.retention_days,
                "Tags": [
                    {"Key": "application", "Value": context.application_name},
                    {"Key": "environment", "Value": context.environment},
                    {"Key": "owner", "Value": "agentic-deployment"},
                ],
            },
        },
        "HealthCloudTrailLogPolicy": {
            "Type": "AWS::Logs::ResourcePolicy",
            "Properties": {
                "PolicyName": f"{context.application_name}-health-events",
                "PolicyDocument": {
                    "Fn::Sub": [
                        (
                            '{"Version":"2012-10-17","Statement":[{"Effect":"Allow",'
                            '"Principal":{"Service":"events.amazonaws.com"},'
                            '"Action":["logs:CreateLogStream","logs:PutLogEvents"],'
                            '"Resource":"${LogArn}:*"}]}'
                        ),
                        {"LogArn": log_group_arn},
                    ]
                },
            },
        },
        "HealthCloudTrailRule": {
            "Type": "AWS::Events::Rule",
            "DependsOn": "HealthCloudTrailLogPolicy",
            "Properties": {
                "Description": "AgentCore control-plane mutations delivered by CloudTrail",
                "EventPattern": {
                    "source": ["aws.bedrock-agentcore"],
                    "detail-type": ["AWS API Call via CloudTrail"],
                    "detail": {"eventName": list(detection.event_names)},
                },
                "State": "ENABLED",
                "Targets": [{"Arn": log_group_arn, "Id": "health-cloudtrail-log"}],
            },
        },
        "HealthCloudTrailMetricFilter": {
            "Type": "AWS::Logs::MetricFilter",
            "Properties": {
                "LogGroupName": {"Ref": "HealthCloudTrailLogGroup"},
                "FilterPattern": "{ $.detail.eventName = * }",
                "MetricTransformations": [
                    {
                        "MetricNamespace": f"{context.application_name}/Health",
                        "MetricName": "AgentCoreControlPlaneMutation",
                        "MetricValue": "1",
                        "DefaultValue": 0,
                    }
                ],
            },
        },
    }


__all__ = [
    "FilteredOamDeploymentSpec",
    "HealthObservabilityMaterializationContext",
    "HealthObservabilityMaterializer",
]
