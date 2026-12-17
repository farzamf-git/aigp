/** Synthetic recorded evidence: these checks do not certify a native provider. */
import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { expectReadableTable } from "./table-readability";

const digest = "sha256:" + "a".repeat(64);
const workspaces = [
  { safe: "application:alpha", canonical: "application:alpha", label: "Alpha service", environment: "environment:production", environmentLabel: "Production" },
  { safe: "application:beta", canonical: "application:beta", label: "Beta service", environment: "environment:staging", environmentLabel: "Staging" },
  { safe: "application:organisation:controlled:gamma:environment:qa", canonical: "application:gamma", label: "Gamma service", environment: "environment:qa", environmentLabel: "QA" },
];
async function fixture(page: Page, historical = false) {
  if (test.info().project.name === "narrow") await page.setViewportSize({ width: 320, height: 800 });
  const nowMillis = Date.now(), now = new Date(nowMillis).toISOString(), future = new Date(nowMillis + 3_600_000).toISOString();
  const observedAt = historical ? new Date(nowMillis - 60_000).toISOString() : now;
  const expiresAt = historical ? new Date(nowMillis - 30_000).toISOString() : new Date(nowMillis + 300_000).toISOString();
  const status = historical ? "stale" : "fresh";
  const dayStart = Math.floor(nowMillis / 86_400_000) * 86_400_000 - 2 * 86_400_000;
  const metricStart = Math.floor(nowMillis / 300_000) * 300_000 - 1_200_000;
  const timestamps = [metricStart, metricStart + 600_000].map(value => new Date(value).toISOString());
  const absentTimestamp = new Date(metricStart + 300_000).toISOString().replace("T", " ").replace(".000Z", " UTC");
  const calls: { method: string; path: string; application: string | null; environment: string | null }[] = [], errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/v1/**", async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname;
    calls.push({ method: request.method(), path, application: url.searchParams.get("application_ref"), environment: url.searchParams.get("environment") });
    let result: unknown = [];
    if (path === "/v1/session") result = { subject: "actor:chart-audit", actions: ["*"],
      scope_refs: workspaces.flatMap(workspace => [workspace.safe, workspace.environment]), action_scope_refs: null,
      console_roles: ["admin"], visible_sections: ["overview", "dashboard", "observability"] };
    else if (path === "/v1/scopes") result = workspaces.flatMap(workspace => [
      { scope_type: "application", safe_ref: workspace.safe, display_name: workspace.label, security_domain_ref: "security-domain:controlled",
        environment: workspace.environment, ...(workspace.safe !== workspace.canonical ? {
          application_ref: workspace.canonical, environment_ref: workspace.environment, organisation_ref: "organisation:controlled",
        } : {}) },
      { scope_type: "environment", safe_ref: workspace.environment, display_name: workspace.environmentLabel,
        security_domain_ref: "security-domain:controlled", environment: workspace.environment },
    ]);
    else if (path === "/v1/operations/insights") {
      const workspace = workspaces.find(item => item.safe === url.searchParams.get("application_ref")
        && item.environment === url.searchParams.get("environment"));
      if (!workspace) { await route.fulfill({ status: 403, json: { detail: "Exact authorized workspace is required." } }); return; }
      const costs = [
        { amount: "0.10", currency: "USD", kind: "priced-usage", id: "priced:first" },
        { amount: "0.20", currency: "USD", kind: "priced-usage", id: "priced:second" },
        { amount: "0.40", currency: "EUR", kind: "priced-usage", id: "priced:eur" },
        { amount: "1.00", currency: "USD", kind: "reservation", id: "reservation" },
      ].map(item => ({
        observation_ref: `cost:${workspace.safe}:${item.id}`, ledger_ref: "ledger:controlled", ledger_event_ref: `event:${workspace.safe}:${item.id}`,
        amount: item.amount, currency: item.currency, kind: item.kind, application_ref: workspace.safe, environment: workspace.environment,
        resource_ref: `runtime:${workspace.safe}`, attribution_rule_ref: null, coverage: "complete", source: "ledger:controlled",
        window_start: new Date(dayStart + 36_000_000).toISOString(), window_end: new Date(dayStart + 39_600_000).toISOString(),
        observed_at: observedAt, expires_at: historical ? expiresAt : future, status, price_version: "prices:controlled", trace_ref: null, release_ref: null,
      }));
      result = {
        schema_version: "aigp.enterprise-insights.v1", observed_at: now, application_ref: workspace.safe, environment: workspace.environment,
        assets: { items: [], edges: [], type_counts: {}, source: "source:controlled", counts_scope: "returned-authorized-inventory", truncated: false },
        access: { status: "available", reason: "Controlled current grants.", identity_layers: [], grants: [], routes: [], identity: null },
        attention: { items: [], counts_by_severity: {}, source: "source:controlled" },
        finops: { items: costs, budgets: [], categories: [
          { kind: "priced-usage", currency: "USD", amount: "0.30", status: "observed", observation_count: 2, reason: "Distinct controlled events." },
          { kind: "priced-usage", currency: "EUR", amount: "0.40", status: "observed", observation_count: 1, reason: "A separate currency." },
          { kind: "reservation", currency: "USD", amount: "1.00", status: "observed", observation_count: 1, reason: "A separate accounting class." },
        ], source: "ledger:controlled", reason: "Accounting categories stay separate.", truncated: false, aggregation: "separate-accounting-categories" },
        consumer_operation_status: "available",
        consumer_operations: [{ application_ref: workspace.safe, environment: workspace.environment,
          source: "source:controlled-consumer", truncated: false,
          metrics: [17, 0].map((value, index) => ({ measurement_ref: `measurement:${workspace.safe}:${index}`,
            resource_ref: `application-api:${workspace.safe}`, application_ref: workspace.safe,
            canonical_application_ref: workspace.canonical, environment: workspace.environment, authority_scope_ref: workspace.safe,
            metric: "requests", value: String(value), unit: "Count", statistic: "Sum",
            window_start: timestamps[index], window_end: new Date(metricStart + index * 600_000 + 300_000).toISOString(),
            observed_at: observedAt, expires_at: expiresAt, source: "source:controlled-consumer",
            evidence_class: "provider-live", billing_class: "application-usage", status, coverage: "partial",
            release_ref: `release:${workspace.safe}:1` })),
          health: [{ observation_ref: `health:${workspace.safe}`, resource_ref: `application-api:${workspace.safe}`,
            application_ref: workspace.safe, canonical_application_ref: workspace.canonical, environment: workspace.environment,
            authority_scope_ref: workspace.safe, health: workspace === workspaces[1] ? "unhealthy" : "healthy",
            reason_code: workspace === workspaces[1] ? "REQUEST_FAILURES" : "MEASURED_READY", source: "source:controlled-consumer",
            observed_at: observedAt, expires_at: expiresAt, evidence_class: "provider-live",
            billing_class: "application-usage", status, release_ref: `release:${workspace.safe}:1` }],
        }],
        runtime_infrastructure: [{
          binding_ref: `binding:${workspace.safe}`, application_ref: workspace.canonical, environment: workspace.environment, scope_ref: workspace.safe,
          provider: "provider:controlled", configured_version: "1", native_revision_ref: `native:${workspace.safe}:1`,
          expected_configuration_digest: digest, observed_code_sha256: digest, observation_digest: digest,
          source: "provider:controlled", observed_at: now, expires_at: future, infrastructure_status: "ready", metric_status: "partial",
          coverage: "infrastructure-and-provider-metrics-only", ordinary_traffic_verified: false, reason_code: "CONTROLLED_PERIODS",
          metrics: [
            { metric: "invocations", statistic: "Sum", unit: "Count", values: [3, 7] },
            { metric: "errors", statistic: "Sum", unit: "Count", values: [1, 0] },
            { metric: "duration", statistic: "p95", unit: "Milliseconds", values: [125, 175] },
          ].map(metric => ({ ...metric, timestamps, period_seconds: 300, expected_periods: 3, coverage: "partial-provider-window",
            source: "metrics:controlled", window_start: new Date(metricStart).toISOString(), window_end: new Date(metricStart + 900_000).toISOString(),
            observed_at: now })),
        }],
      };
    } else if (path === "/v1/operations/dashboard") result = {
      observed_at: now, groups: [], fleet: [], health: [], cost_status: "unavailable", model_status: "unavailable", pending_reviews: 0,
    };
    await route.fulfill({ json: result });
  });
  return { calls, errors, absentTimestamp, day: new Date(dayStart).toISOString().slice(0, 10),
    observedAt, expiresAt };
}

async function choose(page: Page, field: string, option: string | RegExp) {
  await page.getByRole("button", { name: new RegExp(field) }).click();
  await page.getByRole("option", { name: option, exact: typeof option === "string" }).click();
}

test("All use cases chart exact dated costs with separate accounting classes, currencies and scoped payloads", async ({ page }) => {
  const state = await fixture(page);
  await page.goto("/dashboard?dashboard=finops");
  await expect(page.getByText("All authorized use cases", { exact: true })).toBeVisible();
  await expect.poll(() => new Set(state.calls.filter(call => call.path === "/v1/operations/insights").map(call => call.application)).size).toBe(3);
  await choose(page, "Chart cost class and currency", "Priced usage · USD");
  await page.getByRole("button", { name: "Exact daily amounts and source observations", exact: true }).click();
  const table = page.getByRole("table", { name: "Exact daily cost observations", exact: true });
  await expect(table.getByRole("row")).toHaveCount(4);
  await expect(table.getByRole("cell", { name: "0.30 USD", exact: true })).toHaveCount(3);
  await expect(table).toContainText("Alpha service");
  await expect(table).toContainText("Beta service");
  await expect(table).toContainText("Gamma service");
  await expect(table).toContainText("ledger:controlled");
  await expect(table.getByRole("cell", { name: state.day, exact: true })).toHaveCount(3);
  await choose(page, "Chart cost class and currency", "Priced usage · EUR");
  await expect(table.getByRole("cell", { name: "0.40 EUR", exact: true })).toHaveCount(3);
  await choose(page, "Chart cost class and currency", "Reservations · USD");
  await expect(table.getByRole("cell", { name: "1.00 USD", exact: true })).toHaveCount(3);
  for (const call of state.calls.filter(item => item.path === "/v1/operations/insights")) {
    expect(workspaces.some(workspace => workspace.safe === call.application && workspace.environment === call.environment)).toBe(true);
  }
  expect(state.calls.every(call => call.method === "GET")).toBe(true);
  expect(state.errors).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
});

test("A selected subset persists across dashboard tabs and runtime details retain measured gaps and genuine zero errors", async ({ page }) => {
  const state = await fixture(page);
  const selectedUrl = `/dashboard?dashboard=health&portfolio=selected&workspace=${encodeURIComponent(workspaces[2].safe)}`;
  await page.goto(selectedUrl);
  await expect(page.getByText("Selected use cases", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Invocations over time", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Measured periods and provenance (2)", exact: true }).click();
  const table = page.getByRole("table", { name: "Measured runtime periods", exact: true });
  await expect(table.getByRole("row")).toHaveCount(3);
  await expect(table.getByRole("cell", { name: "3", exact: true })).toHaveCount(1);
  await expect(table.getByRole("cell", { name: "7", exact: true })).toHaveCount(1);
  await expect(table).not.toContainText(state.absentTimestamp);
  await expect(table).toContainText("metrics:controlled");
  if (test.info().project.name === "narrow") {
    await expectReadableTable(page, table, [200, 100, 190, 360, 270], 2);
    await table.locator('xpath=ancestor::*[@role="region" and @tabindex="0"][1]').evaluate(element => { element.scrollLeft = 0; });
  }
  await expect(page.getByText(/Gaps stay unconnected and are not zero-filled/)).toBeVisible();
  await page.getByRole("tab", { name: "Errors", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Errors over time", exact: true })).toBeVisible();
  await expect(table.getByRole("cell", { name: "0", exact: true })).toHaveCount(1);
  await page.getByRole("tab", { name: "Latency", exact: true }).click();
  await expect(table.getByRole("columnheader", { name: "p95 (Milliseconds)", exact: true })).toBeVisible();
  await expect(table.getByRole("cell", { name: "125", exact: true })).toHaveCount(1);
  await expect(table.getByRole("cell", { name: "175", exact: true })).toHaveCount(1);
  await page.screenshot({ path: test.info().outputPath("recorded-runtime-charts.png"), fullPage: true });
  expect(state.calls.filter(call => call.path === "/v1/operations/insights").every(call =>
    call.application === workspaces[2].safe && call.environment === workspaces[2].environment)).toBe(true);
  await page.getByRole("tab", { name: "FinOps", exact: true }).click();
  expect(new URL(page.url()).searchParams.getAll("workspace")).toEqual([workspaces[2].safe]);
  await choose(page, "Chart cost class and currency", "Priced usage · USD");
  await page.getByRole("button", { name: "Exact daily amounts and source observations", exact: true }).click();
  await expect(page.getByRole("table", { name: "Exact daily cost observations", exact: true }).getByRole("row")).toHaveCount(2);
  await page.getByRole("button", { name: "All use cases", exact: true }).click();
  await expect.poll(() => new Set(state.calls.filter(call => call.path === "/v1/operations/insights").map(call => call.application)).size).toBe(3);
  await expect(page.getByText("All authorized use cases", { exact: true })).toBeVisible();
  expect(state.errors).toEqual([]);
});

test("Populated cost charts and source details are keyboard accessible and fit narrow screens", async ({ page }) => {
  const state = await fixture(page);
  await page.goto("/dashboard?dashboard=finops");
  const selector = page.getByRole("button", { name: /Chart cost class and currency/ });
  await expect(selector).toBeEnabled();
  await selector.focus();
  await page.keyboard.press("Enter");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  const details = page.getByRole("button", { name: "Exact daily amounts and source observations", exact: true });
  await details.focus(); await page.keyboard.press("Enter");
  await expect(page.getByRole("table", { name: "Exact daily cost observations", exact: true })).toBeVisible();
  await expect(page.getByRole("table", { name: "Exact daily cost observations", exact: true })
    .getByRole("cell", { name: "0.30 USD", exact: true })).toHaveCount(3);
  if (test.info().project.name === "narrow") {
    const table = page.getByRole("table", { name: "Exact daily cost observations", exact: true });
    await expectReadableTable(page, table, [170, 130, 180, 130, 360], 3);
    await table.locator('xpath=ancestor::*[@role="region" and @tabindex="0"][1]').evaluate(element => { element.scrollLeft = 0; });
  }
  await page.screenshot({ path: test.info().outputPath("recorded-dashboard-charts.png"), fullPage: true });
  const accessibility = await new AxeBuilder({ page }).include("main").analyze();
  expect(accessibility.violations.filter(item => ["critical", "serious"].includes(item.impact ?? ""))).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  expect(state.calls.every(call => call.method === "GET")).toBe(true);
  expect(state.errors).toEqual([]);
});


test("Application request windows and explicit health retain all use cases and exact subset ownership", async ({ page }) => {
  const state = await fixture(page);
  await page.goto("/dashboard?dashboard=health");
  await expect(page.getByRole("heading", { name: "Requests over time", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Application windows and provenance (6)", exact: true }).click();
  const table = page.getByRole("table", { name: "Measured application windows", exact: true });
  await expect(table.getByRole("row")).toHaveCount(7);
  await expect(table.getByRole("cell", { name: "17", exact: true })).toHaveCount(3);
  await expect(table.getByRole("cell", { name: "0", exact: true })).toHaveCount(3);
  await expect(table).toContainText("Gamma service");
  await expect(table).toContainText("source:controlled-consumer");
  await expect(table.getByRole("cell", { name: new RegExp(`^${state.absentTimestamp}`) })).toHaveCount(0);
  const health = page.getByRole("table", { name: "Application health observations", exact: true });
  await expect(health.getByRole("row")).toHaveCount(4);
  await expect(health).toContainText("unhealthy · current");
  await expect(page.getByText("2 healthy observations", { exact: true })).toBeVisible();
  await page.goto(`/dashboard?dashboard=health&portfolio=selected&workspace=${encodeURIComponent(workspaces[1].safe)}`);
  await page.getByRole("button", { name: "Application windows and provenance (2)", exact: true }).click();
  await expect(table.getByRole("row")).toHaveCount(3);
  await expect(table).toContainText("Beta service");
  await expect(table).not.toContainText("Alpha service");
  await expect(health.getByRole("row")).toHaveCount(2);
  await expect(page.getByText("0 healthy observations", { exact: true })).toBeVisible();
  const accessibility = await new AxeBuilder({ page }).include("main").analyze();
  expect(accessibility.violations.filter(item => ["critical", "serious"].includes(item.impact ?? ""))).toEqual([]);
  await page.screenshot({ path: test.info().outputPath("application-request-health-charts.png"), fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  expect(state.calls.every(call => call.method === "GET")).toBe(true);
  expect(state.errors).toEqual([]);
});

test("Retained cost and request history stays visible with original expiry while stale health remains non-current", async ({ page }) => {
  const state = await fixture(page, true);
  await page.goto("/dashboard?dashboard=finops");
  await choose(page, "Chart cost class and currency", "Priced usage · USD");
  await expect(page.getByText(/retained observations have expired or stale freshness/)).toBeVisible();
  await page.getByRole("button", { name: "Exact daily amounts and source observations", exact: true }).click();
  const costs = page.getByRole("table", { name: "Exact daily cost observations", exact: true });
  await expect(costs.getByRole("cell", { name: "0.30 USD", exact: true })).toHaveCount(3);
  await expect(costs.getByText("Historical", { exact: true })).toHaveCount(3);
  await page.getByRole("button", { name: "Observation freshness and provenance", exact: true }).click();
  const freshness = page.getByRole("table", { name: "Cost observation freshness", exact: true });
  await expect(freshness.getByRole("row")).toHaveCount(7);
  await expect(freshness).toContainText(state.expiresAt.replace("T", " ").replace(".000Z", " UTC"));
  await expect(freshness).toContainText("stale");
  await page.getByRole("tab", { name: "Health & attention", exact: true }).click();
  await expect(page.getByText(/retained windows have expired or stale freshness/)).toBeVisible();
  await page.getByRole("button", { name: "Application windows and provenance (6)", exact: true }).click();
  const requests = page.getByRole("table", { name: "Measured application windows", exact: true });
  await expect(requests.getByRole("cell", { name: "17", exact: true })).toHaveCount(3);
  await expect(requests.getByText("Historical", { exact: true })).toHaveCount(6);
  await expect(requests).toContainText(`valid until ${state.expiresAt.replace("T", " ").replace(".000Z", " UTC")}`);
  const health = page.getByRole("table", { name: "Application health observations", exact: true });
  await expect(health).toContainText("healthy · stale");
  await expect(health).not.toContainText("healthy · current");
  await expect(page.getByText("0 healthy observations", { exact: true })).toBeVisible();
  expect(state.calls.every(call => call.method === "GET")).toBe(true);
  expect(state.errors).toEqual([]);
});
