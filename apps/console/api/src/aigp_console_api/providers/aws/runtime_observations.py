"""Read-only, exact-binding Lambda infrastructure and measured operational evidence.

An Active Lambda configuration is ready infrastructure, not evidence that an
application is serving governed traffic. No invocation, log payload query,
provider mutation or inferred billing occurs in this adapter.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.onboarding.observation_contracts import (
    MeasuredRuntimeMetric,
    RuntimeInfrastructureEvidence,
)
from aigp_console_api.onboarding_contracts import content_digest

ARN = r"^arn:aws:lambda:([a-z0-9-]+):([0-9]{12}):function:([A-Za-z0-9_-]{1,64}):([1-9][0-9]*)$"


class LambdaRuntimeBinding(ImmutableSchema):
    binding_ref: str = Field(min_length=1, max_length=512)
    application_ref: str = Field(min_length=1, max_length=512)
    environment: str = Field(pattern=r"^environment:", max_length=512)
    scope_ref: str = Field(min_length=1, max_length=512)
    qualified_function_arn: str = Field(pattern=ARN)
    code_sha256: str = Field(pattern=r"^[A-Za-z0-9+/]{43}=$")
    configuration_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    owner_ref: str = Field(min_length=1, max_length=512)
    freshness_seconds: int = Field(default=120, ge=30, le=900)
    metric_window_seconds: int = Field(default=3600, ge=300, le=86400, multiple_of=300)


LambdaRuntimeEvidence = RuntimeInfrastructureEvidence


class LambdaRuntimeObserver:
    def __init__(self, approved_bindings, *, lambda_client=None, cloudwatch_client=None, now=None):
        self.bindings = {value.binding_ref: value for value in approved_bindings}
        if len(self.bindings) != len(approved_bindings):
            raise ValueError("Runtime binding references must be unique")
        self.lambda_client, self.cloudwatch_client = lambda_client, cloudwatch_client
        self.now = now or (lambda: datetime.now(UTC))

    def observe(self, *, binding_ref, application_ref, environment, scope_ref):
        binding = self.bindings.get(binding_ref)
        if binding is None or (binding.application_ref, binding.environment, binding.scope_ref) \
                != (application_ref, environment, scope_ref):
            raise ValueError("Runtime observation requires an exact deployment-approved application scope")
        match = re.fullmatch(ARN, binding.qualified_function_arn)
        region, _account, function_name, version = match.groups()
        client = self.lambda_client
        metrics_client = self.cloudwatch_client
        if client is None:
            import boto3

            from agentic_harness.shared.aws import sdk_config
            client = boto3.client("lambda", region_name=region, config=sdk_config(connect_timeout=2, read_timeout=3, total_max_attempts=1))
        observed_at = self.now()
        status, reason, safe = "unavailable", "native-runtime-read-unavailable", {}
        try:
            configuration = client.get_function_configuration(FunctionName=binding.qualified_function_arn)
            base_arn = binding.qualified_function_arn.rsplit(":", 1)[0]
            tags = client.list_tags(Resource=base_arn).get("Tags", {})
            # Tags are an ownership cross-check after a separately approved binding.
            # They never authorize a request or substitute for scoped grants.
            if (
                configuration.get("FunctionArn") not in {base_arn, binding.qualified_function_arn}
                or configuration.get("Version") != version
                or configuration.get("CodeSha256") != binding.code_sha256
                or tags.get("aigp:application_ref") != application_ref
                or tags.get("aigp:environment") != environment
                or tags.get("aigp:scope_ref") != scope_ref
            ):
                status, reason = "mismatched", "native-runtime-binding-mismatch"
            else:
                status = ("ready" if configuration.get("State") == "Active"
                          and configuration.get("LastUpdateStatus") in {None, "Successful"} else "not-ready")
                reason = "native-infrastructure-ready" if status == "ready" else "native-infrastructure-not-ready"
                safe = {key: configuration.get(key) for key in ("Version", "CodeSha256", "RevisionId")}
        except Exception:
            # Do not reflect provider exception text, environment variables or raw configuration.
            pass
        measured, metric_status = (), "unavailable"
        if status in {"ready", "not-ready"}:
            if metrics_client is None:
                import boto3

                from agentic_harness.shared.aws import sdk_config
                metrics_client = boto3.client("cloudwatch", region_name=region, config=sdk_config(connect_timeout=2, read_timeout=3, total_max_attempts=1))
            measured, metric_status = self._metrics(binding, function_name, version, metrics_client, observed_at)
        digest = content_digest({
            "binding": binding.model_dump(mode="json"), "observation": safe, "observed_at": observed_at,
            "infrastructure_status": status, "metrics": measured,
        })
        return LambdaRuntimeEvidence(
            binding_ref=binding.binding_ref, application_ref=application_ref, environment=environment,
            scope_ref=scope_ref, observed_at=observed_at, provider="aws-lambda",
            source="aws-lambda-qualified-configuration-and-tags",
            expires_at=observed_at + timedelta(seconds=binding.freshness_seconds),
            infrastructure_status=status, configured_version=safe.get("Version"),
            observed_code_sha256=safe.get("CodeSha256"),
            expected_configuration_digest=binding.configuration_digest,
            native_revision_ref=safe.get("RevisionId"), observation_digest=digest,
            metrics=measured, metric_status=metric_status, reason_code=reason,
        )

    def _metrics(self, binding, function_name, version, client, observed_at):
        # End at the last complete five-minute boundary; late data remains a
        # provider-window coverage limitation, never a final invoice or app SLA.
        window_end = datetime.fromtimestamp(int(observed_at.timestamp()) // 300 * 300, UTC)
        window_start = window_end - timedelta(seconds=binding.metric_window_seconds)
        dimensions = [{"Name": "FunctionName", "Value": function_name},
                      {"Name": "Resource", "Value": f"{function_name}:{version}"}]
        definitions = (
            ("invocations", "Invocations", "Sum", "Count"),
            ("errors", "Errors", "Sum", "Count"),
            ("duration", "Duration", "p95", "Milliseconds"),
        )
        queries = [{
            "Id": metric, "MetricStat": {"Metric": {"Namespace": "AWS/Lambda", "MetricName": native,
                                                    "Dimensions": dimensions},
                                       "Period": 300, "Stat": statistic, "Unit": unit},
            "ReturnData": True,
        } for metric, native, statistic, unit in definitions]
        try:
            by_id = {name: {"points": {}, "complete": True} for name, *_ in definitions}
            token, seen_tokens = None, set()
            for _ in range(4):
                arguments = dict(MetricDataQueries=queries, StartTime=window_start,
                                 EndTime=window_end, ScanBy="TimestampAscending", MaxDatapoints=900)
                if token is not None:
                    arguments["NextToken"] = token
                response = client.get_metric_data(**arguments)
                rows = response.get("MetricDataResults", [])
                ids = [row["Id"] for row in rows]
                if len(ids) != len(set(ids)) or set(ids) - set(by_id):
                    raise ValueError("Unexpected runtime metric identity")
                for row in rows:
                    target = by_id[row["Id"]]
                    values, timestamps = row.get("Values", ()), row.get("Timestamps", ())
                    if len(values) != len(timestamps):
                        raise ValueError("Runtime metric values do not match timestamps")
                    target["complete"] &= row.get("StatusCode") == "Complete"
                    for timestamp, value in zip(timestamps, values, strict=True):
                        if timestamp in target["points"] and target["points"][timestamp] != value:
                            raise ValueError("Conflicting paginated runtime metric point")
                        target["points"][timestamp] = value
                    if len(target["points"]) > 300:
                        raise ValueError("Runtime metric exceeds its bounded window")
                token = response.get("NextToken")
                if token is None:
                    break
                if (not isinstance(token, str) or not token or len(token) > 4096
                        or token in seen_tokens):
                    raise ValueError("Invalid runtime metric pagination")
                seen_tokens.add(token)
            measured = []
            for metric, _native, statistic, unit in definitions:
                row = by_id[metric]
                timestamps = tuple(sorted(row["points"]))
                values = tuple(row["points"][stamp] for stamp in timestamps)
                expected_periods = binding.metric_window_seconds // 300
                expected_timestamps = {
                    window_start + timedelta(seconds=index * 300) for index in range(expected_periods)
                }
                complete = (row["complete"] and token is None
                            and set(timestamps) == expected_timestamps)
                coverage = ("complete-provider-window" if values and complete
                            else "partial-provider-window" if values else "unavailable")
                measured.append(MeasuredRuntimeMetric(
                    metric=metric, statistic=statistic, unit=unit, window_start=window_start,
                    window_end=window_end, observed_at=observed_at, values=tuple(values),
                    timestamps=tuple(timestamps), coverage=coverage, source="aws-cloudwatch-get-metric-data",
                    expected_periods=expected_periods,
                ))
            status = ("available" if all(item.coverage == "complete-provider-window" for item in measured)
                      else "partial" if any(item.values for item in measured) else "unavailable")
            return tuple(measured), status
        except Exception:
            return (), "unavailable"
