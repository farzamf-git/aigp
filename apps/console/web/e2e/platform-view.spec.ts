// Platform view e2e (mocked API): summary, agent sessions, triage and unknown values.
import { expect, test, type Page } from "@playwright/test";

const row = (ref: string, name: string, extra: Record<string, unknown>) => ({ application_ref: ref, display_name: name, lob: "retail-banking", health: "ok", alarms: 0,
  cost: [], cost_as_of: null, error_rate: null, quality_status: "unknown", pending_reviews: 0, trace_refs: [], links: [], ...extra });
const platform = { lobs: ["retail-banking"], truncated: false, links: [], links_reason: "No CloudWatch dashboard is published yet.", rows: [
  row("application:onboarding", "onboarding-agent", { health: "warning", alarms: 1, error_rate: "0.004", quality_status: "observed", trace_refs: ["1-a"], pending_reviews: 1,
    cost: [{ kind: "priced-usage", currency: "USD", amount: "12.40", status: "observed" }], cost_as_of: "2026-12-12T02:00:00Z" }),
  row("application:claims", "claims-triage", {}),
] };

async function mock(page: Page, triage: "proposed" | "unavailable" = "proposed") {
  await page.route("**/v1/observer/platform**", route => route.fulfill({ json: platform }));
  await page.route("**/v1/observer/findings", route => route.request().method() === "GET" ? route.fulfill({ json: [] }) : route.fallback());
  await page.route("**/v1/observe/conversations/**", route => route.request().url().includes("missing")
    ? route.fulfill({ status: 503, json: { detail: "The conversation view is not configured for this Console." } })
    : route.fulfill({ json: { session_id: "sess-1", cost_usd: "0.0042", trace_ids: ["1-a"], hops: [
      { timestamp: "2026-12-12T02:00:02Z", source: "tool", name: "doc-search", trace_id: "1-a", cost_usd: null, log_group: "g", event: {} },
      { timestamp: "2026-12-12T02:00:01Z", source: "runtime", name: "invoke", trace_id: "1-a", cost_usd: "0.0042", log_group: "g", event: {} }] } }));
  await page.route("**/v1/observer/triage", route => route.fulfill({ json: { agent_id: "observability_triage", persona: "health", status: triage,
    summary: triage === "proposed" ? "Retry rule too loose for doc-search" : "No model is configured for the triage agent.",
    answer: triage === "proposed" ? "41 retries in the last hour on doc-search." : null, recommendations: triage === "proposed" ? ["Tighten the retry budget"] : [],
    cited_docs: [], rejected_citations: [], docs_pack_digest: null, evaluation: null, model_ref: null, prompt_version: null, proposed_configuration: {} } }));
}

test("platform view summarises cost and quality and keeps unknown explicit", async ({ page }, testInfo) => {
  await mock(page);
  await page.goto("/observer");
  await expect(page.getByRole("heading", { name: "Platform view", exact: true })).toBeVisible();
  await expect(page.getByText("12.40 USD priced-usage · 1 use case unknown")).toBeVisible();
  await expect(page.getByText("1 of 2 observed · highest 0.40% errors")).toBeVisible();
  await expect(page.getByText("1 alarm · 1 need attention")).toBeVisible();
  if (testInfo.project.name === "desktop") await page.screenshot({ path: "/tmp/s171/shots/platform-view.png", fullPage: true });
});

test("agent sessions list hops in time order and show route errors", async ({ page }) => {
  await mock(page);
  await page.goto("/observer");
  await page.getByLabel("Session ID").fill("sess-1");
  await page.getByRole("button", { name: "Open session" }).click();
  const hops = page.getByRole("table", { name: "Session hops" });
  await expect(hops.getByRole("row").nth(1)).toContainText("invoke");
  await expect(hops.getByRole("row").nth(2)).toContainText("doc-search");
  await expect(page.getByText("cost 0.0042 USD", { exact: false })).toBeVisible();
  await page.getByLabel("Session ID").fill("missing");
  await page.getByRole("button", { name: "Open session" }).click();
  await expect(page.getByText("The conversation view is not configured for this Console.")).toBeVisible();
});

test("investigate with an agent drafts a finding only on request", async ({ page }) => {
  await mock(page);
  await page.goto("/observer");
  await page.getByRole("button", { name: "Select a use case" }).click();
  await page.getByRole("option", { name: "onboarding-agent" }).click();
  await page.getByLabel("Investigate with an agent").fill("Why is cost per request up?");
  await page.getByRole("button", { name: "Investigate", exact: true }).click();
  await expect(page.getByText("Retry rule too loose for doc-search")).toBeVisible();
  const summary = page.getByLabel("Summary", { exact: true });
  await expect(summary).toHaveValue("");
  await page.getByRole("button", { name: "Use as draft" }).click();
  await expect(summary).toHaveValue("41 retries in the last hour on doc-search.");
});

test("an unavailable triage agent says so plainly", async ({ page }) => {
  await mock(page, "unavailable");
  await page.goto("/observer");
  await page.getByRole("button", { name: "Select a use case" }).click();
  await page.getByRole("option", { name: "claims-triage" }).click();
  await page.getByLabel("Investigate with an agent").fill("Anything wrong?");
  await page.getByRole("button", { name: "Investigate", exact: true }).click();
  await expect(page.getByText("The triage agent is unavailable")).toBeVisible();
  await expect(page.getByRole("button", { name: "Use as draft" })).toHaveCount(0);
});
