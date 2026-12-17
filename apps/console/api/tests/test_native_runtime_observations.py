"""Native adapter contract probes with controlled clients, no live AWS claim."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api.onboarding.observation_contracts import MeasuredRuntimeMetric
from aigp_console_api.providers.aws.runtime_observations import (
    LambdaRuntimeBinding,
    LambdaRuntimeObserver,
)

NOW = datetime(2026, 10, 22, 10, 30, tzinfo=UTC)
BASE_ARN = "arn:aws:lambda:us-west-2:123456789012:function:aigp-generic-app"
CODE_SHA = "a" * 43 + "="


@pytest.mark.parametrize("metric,statistic,unit", [
    ("invocations", "p95", "Count"), ("invocations", "Sum", "Milliseconds"),
    ("errors", "p95", "Milliseconds"), ("duration", "Sum", "Milliseconds"),
    ("duration", "p95", "Count"),
])
def test_metric_statistic_and_unit_cannot_misrepresent_native_measurements(metric, statistic, unit):
    with pytest.raises(ValueError, match="statistic/unit"):
        MeasuredRuntimeMetric(
            metric=metric, statistic=statistic, unit=unit,
            window_start=NOW - timedelta(minutes=5), window_end=NOW, observed_at=NOW,
            values=(1.0,), timestamps=(NOW - timedelta(minutes=5),),
            expected_periods=1, coverage="complete-provider-window", source="AWS/Lambda",
        )


def binding():
    return LambdaRuntimeBinding(
        binding_ref="runtime-binding:first", application_ref="application:first",
        environment="environment:test", scope_ref="application-environment:first-test",
        qualified_function_arn=BASE_ARN + ":4", code_sha256=CODE_SHA,
        configuration_digest="sha256:" + "1" * 64, owner_ref="owner:platform",
    )


@shaped("lambda")
class NativeLambda:
    def __init__(self):
        self.requests = []
        self.configuration = {
            "FunctionArn": BASE_ARN, "Version": "4", "CodeSha256": CODE_SHA, "State": "Active",
            "LastUpdateStatus": "Successful", "RevisionId": "native-revision",
            "Environment": {"Variables": {"PASSWORD": "should-never-appear"}},
        }
        self.tags = {"aigp:application_ref": "application:first", "aigp:environment": "environment:test",
                     "aigp:scope_ref": "application-environment:first-test"}

    def get_function_configuration(self, **kwargs):
        self.requests.append(("configuration", kwargs))
        assert kwargs == {"FunctionName": BASE_ARN + ":4"}
        return self.configuration

    def list_tags(self, **kwargs):
        self.requests.append(("tags", kwargs))
        assert kwargs == {"Resource": BASE_ARN}
        return {"Tags": self.tags}


class NativeMetrics:
    def __init__(self, *, empty=False, partial=False, missing_period=False):
        self.requests = []
        self.empty, self.partial, self.missing_period = empty, partial, missing_period

    def get_metric_data(self, **kwargs):
        self.requests.append(kwargs)
        assert kwargs["StartTime"] == NOW - timedelta(hours=1)
        assert kwargs["EndTime"] == NOW
        for query in kwargs["MetricDataQueries"]:
            assert query["MetricStat"]["Metric"]["Namespace"] == "AWS/Lambda"
            assert query["MetricStat"]["Metric"]["Dimensions"] == [
                {"Name": "FunctionName", "Value": "aigp-generic-app"},
                {"Name": "Resource", "Value": "aigp-generic-app:4"},
            ]
        timestamps = tuple(NOW - timedelta(minutes=60 - index * 5) for index in range(12))
        if self.missing_period:
            timestamps = timestamps[:-1]
        return {"MetricDataResults": [{
            "Id": query["Id"], "Values": [] if self.empty else [1.0] * len(timestamps),
            "Timestamps": [] if self.empty else timestamps,
            "StatusCode": "PartialData" if self.partial else "Complete",
        } for query in kwargs["MetricDataQueries"]]}


def observe(native=None, metrics=None, **overrides):
    native = native or NativeLambda()
    metrics = metrics or NativeMetrics()
    observer = LambdaRuntimeObserver((binding(),), lambda_client=native,
                                     cloudwatch_client=metrics, now=lambda: NOW)
    return observer.observe(**{
        "binding_ref": binding().binding_ref, "application_ref": binding().application_ref,
        "environment": binding().environment, "scope_ref": binding().scope_ref, **overrides,
    }), native, metrics


def test_native_active_configuration_is_ready_and_never_running_or_business_healthy():
    result, native, metrics = observe()
    assert result.infrastructure_status == "ready"
    assert result.ordinary_traffic_verified is False
    assert result.coverage == "infrastructure-and-provider-metrics-only"
    assert result.metric_status == "available"
    assert all(row.coverage == "complete-provider-window" for row in result.metrics)
    assert "PASSWORD" not in result.model_dump_json()
    assert "should-never-appear" not in result.model_dump_json()
    assert result.expires_at == NOW + timedelta(seconds=120)
    assert len(native.requests) == 2
    assert len(metrics.requests) == 1


@pytest.mark.parametrize("overrides", [
    {"application_ref": "application:other"}, {"environment": "environment:other"},
    {"scope_ref": "application-environment:other"}, {"binding_ref": "unapproved:runtime"},
])
def test_another_scope_or_caller_runtime_ref_never_reaches_provider(overrides):
    native, metrics = NativeLambda(), NativeMetrics()
    with pytest.raises(ValueError, match="exact deployment-approved"):
        observe(native, metrics, **overrides)
    assert not native.requests and not metrics.requests


@pytest.mark.parametrize("field,value", [
    ("FunctionArn", BASE_ARN + "-other"), ("Version", "5"), ("CodeSha256", "b" * 43 + "="),
])
def test_native_wrong_version_code_or_resource_never_queries_metrics(field, value):
    native, metrics = NativeLambda(), NativeMetrics()
    native.configuration[field] = value
    result, _, _ = observe(native, metrics)
    assert result.infrastructure_status == "mismatched"
    assert result.metric_status == "unavailable"
    assert result.metrics == ()
    assert not metrics.requests


def test_current_provider_ownership_tags_cannot_substitute_another_application():
    native, metrics = NativeLambda(), NativeMetrics()
    native.tags["aigp:application_ref"] = "application:other"
    result, _, _ = observe(native, metrics)
    assert result.infrastructure_status == "mismatched"
    assert not metrics.requests


def test_missing_metrics_are_unavailable_not_zero_cost_or_zero_requests():
    result, _, _ = observe(metrics=NativeMetrics(empty=True))
    assert result.metric_status == "unavailable"
    assert all(row.values == () and row.coverage == "unavailable" for row in result.metrics)
    assert "cost" not in result.model_dump()


@pytest.mark.parametrize("metrics", [NativeMetrics(partial=True), NativeMetrics(missing_period=True)])
def test_native_complete_query_with_missing_periods_does_not_claim_full_coverage(metrics):
    result, _, _ = observe(metrics=metrics)
    assert result.metric_status == "partial"
    assert all(row.coverage == "partial-provider-window" for row in result.metrics)


def test_native_error_message_and_provider_secrets_are_not_returned():
    class FailedLambda(NativeLambda):
        def get_function_configuration(self, **kwargs):
            raise RuntimeError("credential-or-private-config-value")
    result, _, metrics = observe(native=FailedLambda())
    assert result.infrastructure_status == "unavailable"
    assert "credential-or-private-config-value" not in result.model_dump_json()
    assert not metrics.requests


def test_unqualified_and_mutable_latest_runtime_configuration_is_rejected():
    values = binding().model_dump(mode="json")
    for arn in (BASE_ARN, BASE_ARN + ":$LATEST", BASE_ARN + ":alias-name"):
        with pytest.raises(ValueError):
            LambdaRuntimeBinding.model_validate({**values, "qualified_function_arn": arn})


def test_percentiles_remain_per_native_period_not_an_invented_window_rollup():
    result, _, _ = observe()
    duration = next(row for row in result.metrics if row.metric == "duration")
    assert duration.statistic == "p95"
    assert duration.period_seconds == 300
    assert len(duration.values) == 12
    assert duration.expected_periods == 12


class PagedMetrics(NativeMetrics):
    def __init__(self, *, repeated=False, conflict=False, endless=False):
        super().__init__()
        self.repeated, self.conflict, self.endless = repeated, conflict, endless

    def get_metric_data(self, **kwargs):
        result = super().get_metric_data(**kwargs)
        index = len(self.requests) - 1
        if index:
            assert kwargs["NextToken"] == "page:" + str(index)
        for row in result["MetricDataResults"]:
            selection = slice(index * 6, (index + 1) * 6)
            row["Timestamps"] = row["Timestamps"][selection]
            row["Values"] = row["Values"][selection]
            if self.conflict and index == 1:
                row["Timestamps"] = (NOW - timedelta(hours=1),)
                row["Values"] = [2.0]
        if not index or self.repeated or self.endless:
            result["NextToken"] = "page:1" if self.repeated else "page:" + str(index + 1)
        return result


def test_native_metric_pagination_joins_complete_exact_window():
    result, _, metrics = observe(metrics=PagedMetrics())
    assert result.metric_status == "available" and len(metrics.requests) == 2
    assert all(len(row.values) == 12 and row.coverage == "complete-provider-window" for row in result.metrics)


@pytest.mark.parametrize("kwargs", [{"repeated": True}, {"conflict": True}])
def test_bad_native_metric_pages_never_claim_partial_success(kwargs):
    result, _, metrics = observe(metrics=PagedMetrics(**kwargs))
    assert result.metric_status == "unavailable" and result.metrics == () and len(metrics.requests) == 2


def test_native_metric_pagination_is_bounded_and_marks_incomplete_window():
    result, _, metrics = observe(metrics=PagedMetrics(endless=True))
    assert len(metrics.requests) == 4 and result.metric_status == "partial"
    assert all(row.coverage == "partial-provider-window" for row in result.metrics)
