"""Separate scoped budget constraints do not inflate a portfolio spending total."""
from datetime import timedelta

import pytest

from apps.console.api.tests.test_approved_consumer_projection import ARN, NativeQuery, native
from apps.console.api.tests.test_budget_balance_projection import budget_event
from apps.console.api.tests.test_enterprise_insights_http import native_http as base_native_http
from apps.console.api.tests.test_enterprise_insights_http import query, use_principal
from apps.console.api.tests.test_onboarding_lifecycle import principal
from aigp_console_api import enterprise_insights
from aigp_console_api.contracts import utc_now
from aigp_console_api.providers.aws.consumer_finops import ConsumerFinOpsProvider
from aigp_console_api.providers.aws.consumer_projection import (
    ConsumerProjectionBinding,
    ConsumerProjectionReader,
)


@pytest.fixture
def native_http(monkeypatch):
    return base_native_http.__wrapped__(monkeypatch)


def test_all_and_subset_queries_keep_four_constraints_per_workspace_without_priced_usage(native_http, monkeypatch):
    client, _, _, first, second = native_http
    now = utc_now()
    feeds, pages = [], []
    for bound in (first, second):
        partition = "OBS#" + bound.scope_ref
        feed = ConsumerProjectionBinding(binding_ref="feed:" + bound.scope_ref,
            application_ref=bound.application_ref, scope_ref=bound.scope_ref, environment=bound.environment,
            table_arn=ARN, partition_value=partition, resource_refs=("provider:approved",),
            permitted_sources=("ledger:approved",))
        feeds.append(feed)
        rows = []
        for number, (scope, period) in enumerate((("application", "day"), ("application", "month"),
                                                 ("agent", "day"), ("agent", "month")), 1):
            row = budget_event(number=number, budget_ref=f"budget:{bound.scope_ref}:{scope}:{period}",
                scope=scope, period=period, ledger_ref="ledger:" + bound.scope_ref,
                evidence_refs=["reservation:" + bound.scope_ref],
                window_start=(now - timedelta(hours=1)).isoformat(),
                window_end=(now + timedelta(hours=23)).isoformat())
            row.update(application_ref=bound.application_ref, environment=bound.environment,
                scope_ref=bound.scope_ref, resource_ref="provider:approved",
                observed_at=now.isoformat(), expires_at=(now + timedelta(seconds=120)).isoformat())
            rows.append(native(row, partition))
        pages.append({"Items": rows})
    native_client = NativeQuery([*pages, pages[0]])
    provider = ConsumerFinOpsProvider(ConsumerProjectionReader(feeds, clients={ARN: native_client}, now=lambda: now))
    monkeypatch.setenv("AIGP_CONSOLE_FINOPS_FACTORY", "owner:approved")
    monkeypatch.setattr(enterprise_insights, "load_extension", lambda _: provider)
    use_principal(client, principal(actions="fleet:read,registry:read", scopes=f"{first.scope_ref},{second.scope_ref}"))
    for selected in (first, second, first):
        result = client.get("/v1/operations/insights", params=query(selected))
        assert result.status_code == 200, result.text
        money = result.json()["finops"]
        assert len(money["budgets"]) == 4
        assert {row["committed_balance"] for row in money["budgets"]} == {"0.160005"}
        assert money["items"] == [] and all(row["amount"] is None for row in money["categories"])
        assert all(row["application_ref"] == selected.scope_ref for row in money["budgets"])
        assert all(row["budget_ref"].startswith("budget:" + selected.scope_ref + ":") for row in money["budgets"])
        assert "0.640020" not in result.text
    assert [request["ExpressionAttributeValues"][":partition"]["S"] for request in native_client.requests] == [
        "OBS#" + first.scope_ref, "OBS#" + second.scope_ref, "OBS#" + first.scope_ref]
    use_principal(client, principal(actions="fleet:read,registry:read", scopes=first.scope_ref))
    denied = client.get("/v1/operations/insights", params=query(second))
    assert denied.status_code == 403 and second.scope_ref not in denied.text
    assert len(native_client.requests) == 3
