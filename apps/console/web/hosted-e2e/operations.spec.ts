// Hosted e2e: live operations drill-down and the helper agent on its configured model.
import { expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { api, login, test } from "./helpers";

test("live operations drill-down preserves deployment lineage and reports native telemetry availability", async ({ page }) => {
  await login(page, undefined, true, "/dashboard");
  const path = "/v1/operations/dashboard?application_ref=application%3Areference&environment=environment%3Areference";
  const dashboard = await api(page, path);
  expect(dashboard.status).toBe(200);
  expect(dashboard.cache_control).toContain("no-store");
  expect(dashboard.body.groups.length).toBeGreaterThan(0);
  const instances = dashboard.body.groups.flatMap((group: any) => group.instances);
  expect(instances.length).toBeGreaterThan(0);
  const selected = instances.find((item: any) => item.instance_kind === "deployment") ?? instances[0];
  await page.goto(`/dashboard?resource=${encodeURIComponent(selected.resource_ref)}`);
  const inspector = page.getByRole("complementary", { name: "Resource inspector" });
  await expect(inspector).toBeVisible();
  await expect(inspector.getByRole("heading", { name: selected.label, exact: true })).toBeVisible();
  const detail = await api(page, `/v1/operations/resources/${encodeURIComponent(selected.resource_ref)}`);
  expect(detail.status).toBe(200);
  expect(detail.body.instance.application_ref).toBe("application:reference");
  expect(detail.body.instance.environment).toBe("environment:reference");
  if (selected.delivery_setup_snapshot) {
    expect(detail.body.instance.delivery_setup_snapshot).toEqual(selected.delivery_setup_snapshot);
    expect(detail.body.instance.owner_ref).toBe(selected.delivery_setup_snapshot.owner_ref);
    expect(detail.body.instance.use_case).toBe(selected.delivery_setup_snapshot.use_case);
  }
  for (const tab of ["Traces", "Logs"]) {
    await inspector.getByRole("tab", { name: tab, exact: true }).click();
    await expect(inspector.getByText(detail.body.telemetry_reason, { exact: true })).toBeVisible();
  }
  await inspector.getByRole("link", { name: "Open full observability workspace", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Observability", exact: true })).toBeVisible();
  await page.getByRole("textbox", { name: "Find a resource", exact: true }).fill("no-resource-can-match-this-acceptance-query");
  await expect(page.getByText("No authorized resources match your search.", { exact: true })).toBeVisible();
  await page.goto("/dashboard?dashboard=finops");
  await expect(page.getByRole("tab", { name: "FinOps", exact: true })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("heading", { name: "Cost observations", exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Models", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Model & inference bindings", exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Health & attention", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Needs attention", exact: true })).toBeVisible();
  await page.goto("/hitl");
  await expect(page.getByRole("heading", { name: "Human review", exact: true })).toBeVisible();
  const reviews = await api(page, "/v1/operations/hitl?application_ref=application%3Areference&environment=environment%3Areference");
  expect(reviews.status).toBe(200);
  expect((await api(page, "/v1/operations/dashboard?application_ref=application%3Aunassigned&environment=environment%3Areference")).status).toBe(403);
  expect([403, 404]).toContain((await api(page, "/v1/operations/resources/resource%3Aunassigned")).status);
  test.info().annotations.push({ type: "live-operations", description: JSON.stringify({
    groups: dashboard.body.groups.length, instances: instances.length, selected: selected.resource_ref,
    trace_status: detail.body.trace_status, log_status: detail.body.log_status,
    cost_status: dashboard.body.cost_status, pending_reviews: reviews.body.length,
    scope: "Scoped persisted deployment/configuration projections; native adapters retain their reported availability.",
  }) });
});

test("live helper invokes its configured model and leaves resources unchanged; Observer stays read-only", async ({ page, browser }) => {
  await login(page, undefined, true, "/dashboard");
  const before = (await api(page, "/v1/jobs")).body.map((job: any) => job.job_ref).sort();
  await page.getByRole("button", { name: "AIGP assistant", exact: true }).click();
  await page.getByRole("textbox", { name: "What would you like to set up?", exact: true }).fill(
    "Explain the current fleet observation and the next safe inspection step. Return no configuration changes.");
  await page.getByRole("button", { name: "Ask assistant", exact: true }).click();
  const conversation = page.getByRole("log", { name: "Assistant conversation", exact: true });
  await expect(conversation.getByText("Model: amazon.nova-lite-v1:0", { exact: true })).toBeVisible({ timeout: 60_000 });
  await conversation.getByRole("button", { name: "Review proposed configuration", exact: true }).click();
  await expect(conversation.getByText("This response has not changed any resource.", { exact: false })).toBeVisible();
  expect((await api(page, "/v1/jobs")).body.map((job: any) => job.job_ref).sort()).toEqual(before);
  const invalid = await api(page, "/v1/assistant/proposals", "POST", {
    section: "dashboard", application_ref: "application:reference", environment: "environment:reference",
    message: "Inspect fleet", context: { authorization: "*" },
  });
  expect(invalid.status).toBe(422);
  const denied = await api(page, "/v1/assistant/proposals", "POST", {
    section: "dashboard", application_ref: "application:unassigned", environment: "environment:reference",
    message: "Inspect fleet",
  });
  expect(denied.status).toBe(403);
  const context = await browser.newContext({ baseURL: process.env.AIGP_CONSOLE_URL });
  try {
    const executor = await context.newPage();  // an Execute read: the cost helper only explains, never applies
    await login(executor, JSON.parse(readFileSync(process.env.AIGP_CONSOLE_OPERATOR_CREDENTIALS_FILE!, "utf8")), true, "/dashboard?dashboard=finops");
    const response = await api(executor, "/v1/assistant/proposals", "POST", {
      section: "finops", application_ref: "application:reference", environment: "environment:reference",
      message: "Explain the cost observation limitations without proposing changes.",
    });
    expect(response.status).toBe(200);
    expect(response.body.source).toBe("bedrock");
    expect(response.body.can_apply).toBe(false);
    expect(response.body.applies_automatically).toBe(false);
    expect((await api(executor, "/v1/assistant/proposals", "POST", {
      section: "build", application_ref: "application:reference", environment: "environment:reference",
      system_ref: "system:reference", message: "Change delivery",
    })).status).toBe(403);
    test.info().annotations.push({ type: "native-model-helper", description: JSON.stringify({
      source: response.body.source, model: response.body.model_ref, can_apply: response.body.can_apply,
      applies_automatically: response.body.applies_automatically, context_digest: response.body.context_digest,
    }) });
  } finally { await context.close(); }
});
