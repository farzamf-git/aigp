import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import seed from "./seed.json" with { type: "json" };

// Controlled application/environment projections; no provider activity is asserted.
async function portfolioFixture(page: Page, role: "observer" | "builder" | "mixed" | "allocated" | "mixed-reader" | "administrator" = "observer") {
  const sample = "application:sample", other = "application:other";
  const prod = "environment:prod", dev = "environment:dev";
  const scope = (safe_ref: string, application_ref: string, environment_ref: string, display_name: string, security_domain_ref = "domain:one") => ({
    safe_ref, application_ref, environment_ref, display_name, security_domain_ref,
    scope_type: "application", environment: environment_ref, parent_ref: environment_ref,
  });
  const scopes = [
    ...[prod, dev].map(safe_ref => ({
      safe_ref, display_name: safe_ref === prod ? "Production" : "Development", environment: safe_ref,
      scope_type: "environment", parent_ref: null, security_domain_ref: "domain:one",
    })),
    scope("workspace:sample-prod", sample, prod, "Sample service"),
    scope("workspace:sample-dev", sample, dev, "Sample service"),
    scope("workspace:other-prod", other, prod, "Other service"),
  ];
  const now = new Date().toISOString(), future = new Date(Date.now() + 300_000).toISOString();
  const deployment = (application_ref: string, environment: string, id: string, running = false) => ({
    deployment_ref: `deployment:${id}`, review_ref: `review:${id}`, candidate_ref: `candidate:${id}`,
    application_ref, environment, system_ref: `system:${id}`, release_id: `release:${id}`,
    target_ref: `target:${id}`, provider: "aws", agent_refs: [], source_revision: `source:${id}`,
    system_digest: "sha256:" + "a".repeat(64), control_profile_ref: "control:sample@1",
    control_profile_digest: "sha256:" + "b".repeat(64), deployed_by_ref: "actor:operator",
    verified_at: now, evidence_refs: [`evidence:${id}`], deployment_status: "current",
    runtime_status: running ? "running" : "unknown", telemetry_status: running ? "fresh" : "unknown",
    health_status: running ? "healthy" : "unknown", health_observed_at: running ? now : null,
    freshness_seconds: null, lineage_refs: [`lineage:${id}`], runtime_agent_refs: [],
    runtime_evidence_refs: running ? [`evidence:runtime-${id}`] : [], runtime_location_ref: running ? "location:controlled" : null,
    runtime_observation_ref: running ? `observation:${id}` : null, runtime_observed_at: running ? now : null,
    runtime_expires_at: running ? future : null, runtime_owner_ref: running ? "team:operations" : null,
    runtime_source: running ? "inventory:controlled" : null, setup_snapshot: null,
    delivery_setup_snapshot: {
      application_ref, system_ref: `system:${id}`, use_case: application_ref === sample ? "Sample workload" : "Other workload",
      owner_ref: "team:sample", sdk_ref: "sdk:0.3.0", runtime_ref: "runtime:python", orchestration_ref: "orchestration:temporal",
      identity_ref: "identity:sample", budget_profile_ref: "budget:sample", evaluation_profile_refs: [],
      required_gate_refs: [], version: "1", updated_at: now, updated_by_ref: "actor:builder",
      digest: "sha256:" + "c".repeat(64),
    },
  });
  const fleet = [
    deployment(sample, prod, "sample-prod", true), deployment(sample, dev, "sample-dev"),
    deployment(other, prod, "other-prod"),
    deployment("application:outside", prod, "foreign-payload", true),
  ];
  const operationalScopes = [sample, other, prod, dev, "workspace:sample-prod", "workspace:sample-dev", "workspace:other-prod"];
  const state = {
    calls: [] as { method: string; path: string; search: string; body: unknown }[],
    actions: role === "administrator" ? ["*"] : role === "builder" ? ["build:read"] : role === "mixed" ? ["fleet:read", "execute:read"]
      : role === "mixed-reader" ? ["build:read", "fleet:read"] : ["fleet:read"],
    grants: role === "administrator" ? { "*": operationalScopes } : role === "builder" ? { "build:read": operationalScopes }
      : role === "mixed" ? { "fleet:read": [sample], "execute:read": [prod] }
      : role === "allocated" ? { "fleet:read": ["workspace:sample-prod", prod] }
      : role === "mixed-reader" ? { "build:read": [sample, "workspace:sample-prod", "workspace:sample-dev"], "fleet:read": [other, prod, "workspace:other-prod"] }
      : { "fleet:read": operationalScopes },
    fleet, scopes, inventoryPayload: undefined as unknown, workspaceFleet: {} as Record<string, unknown>,
  };
  await page.addInitScript(() => sessionStorage.setItem("aigp.console.scope", "workspace:sample-prod"));
  await page.route("**/v1/**", async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname;
    state.calls.push({ method: request.method(), path, search: url.search, body: request.postData() ? request.postDataJSON() : null });
    let data: unknown;
    if (path === "/v1/session") data = {
      subject: "actor:portfolio-reader", actions: state.actions, action_scope_refs: state.grants,
      scope_refs: operationalScopes, console_roles: role === "administrator" ? ["administrator"] : role === "builder" ? ["builder"] : ["observer"],
      visible_sections: role === "builder" ? ["overview", "build", "releases"] : ["overview", "fleet"],
    };
    else if (path === "/v1/scopes") data = state.scopes;
    else if (path === "/v1/execute/fleet") data = state.inventoryPayload === undefined ? state.fleet : state.inventoryPayload;
    else if (path === "/v1/build/systems") data = seed.systems;
    else if (path === "/v1/enterprise/governance") data = {
      application_ref: url.searchParams.get("application_ref"), version: 1, controls: seed.control_profiles[0],
      digest: "sha256:" + "b".repeat(64), active_control_profile_ref: null, active_control_profile_digest: null,
      updated_at: now, updated_by_ref: "actor:controlled", enforcement: "binding-and-deployment-gates",
    };
    else if (path === "/v1/control/profiles") data = [];
    else if (path === "/v1/control/configurations") data = {
      application_ref: url.searchParams.get("application_ref"), entries: [], governance_digest: "sha256:" + "b".repeat(64),
      configuration_digest: null, identity: { provider_kind: "development", groups: [], client_ids: [], directory_status: "not-configured" },
    };
    else if (path === "/v1/operations/dashboard" || path === "/v1/operations/insights") {
      const descriptor = state.scopes.find(item => item.scope_type === "application"
        && item.safe_ref === url.searchParams.get("application_ref")
        && item.environment_ref === url.searchParams.get("environment"));
      if (!descriptor || !("application_ref" in descriptor)) return route.fulfill({ status: 403, json: { detail: "No exact workspace is assigned." } });
      data = path.endsWith("/dashboard")
        ? { observed_at: now, groups: [], fleet: state.inventoryPayload === undefined
          ? state.workspaceFleet[descriptor.safe_ref] ?? state.fleet.filter(row => row.application_ref === descriptor.application_ref && row.environment === descriptor.environment_ref)
          : state.inventoryPayload, health: [], cost_status: "unavailable", model_status: "unavailable", pending_reviews: 0 }
        : { schema_version: "aigp.enterprise-insights.v1", observed_at: now, application_ref: descriptor.safe_ref,
          environment: descriptor.environment_ref, runtime_infrastructure: [],
          assets: { items: [], edges: [], type_counts: {}, source: "inventory:controlled", counts_scope: "returned-authorized-inventory", truncated: false },
          access: { status: "not-authorized", reason: "This fixture does not include configured controls.",
            identity_layers: [], grants: [], routes: [], identity: null },
          attention: { items: [], counts_by_severity: {}, source: "inventory:controlled" },
          finops: { items: [], budgets: [], categories: [], source: "ledger:controlled",
            reason: "No financial observations are supplied by this fixture." } };
    }
    else data = [];
    await route.fulfill({ json: data });
  });
  return state;
}

test("Use cases preserve application/environment ownership, gradual detail and explicit workspace selection", async ({ page }, testInfo) => {
  const state = await portfolioFixture(page);
  await page.goto("/dashboard?marker=preserved");
  await expect(page.getByRole("heading", { name: "Choose a dashboard", exact: true })).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Use-case details" })).toHaveCount(0);
  expect(state.calls.some(call => call.path === "/v1/execute/fleet")).toBe(false);
  await page.getByRole("button", { name: /^Use cases Assigned applications/ }).click();
  const catalog = page.getByRole("region", { name: "Assigned use cases" });
  await expect(catalog.getByRole("heading", { name: "Sample service", exact: true })).toBeVisible();
  await expect(catalog.getByRole("heading", { name: "Other service", exact: true })).toBeVisible();
  await expect(catalog.getByText("1 observed running", { exact: true })).toBeVisible();
  await expect(page.getByText(/foreign-payload/)).toHaveCount(0);
  await expect(page.getByRole("complementary", { name: "Use-case details" })).toHaveCount(0);
  await page.getByRole("button", { name: "Inspect Sample service in Development", exact: true }).click();
  const inspector = page.getByRole("complementary", { name: "Use-case details" });
  await expect(inspector).toContainText("workspace:sample-dev");
  await expect(inspector).toContainText("release:sample-dev");
  await expect(inspector).toContainText("No runtime observation");
  await expect(inspector).toContainText("team:sample");
  await expect(inspector).toContainText("No runtime owner observed");
  await expect(inspector).toContainText("actor:operator");
  await expect(inspector).toContainText("sdk:0.3.0");
  expect(state.calls.some(call => call.path === "/v1/execute/fleet")).toBe(false);
  const reads = state.calls.filter(call => call.path === "/v1/operations/dashboard");
  expect(reads.length).toBeGreaterThan(0);
  expect(reads.every(call => {
    const query = new URLSearchParams(call.search);
    return state.scopes.some(scope => scope.safe_ref === query.get("application_ref")
      && "environment_ref" in scope && scope.environment_ref === query.get("environment"));
  })).toBe(true);
  expect(await page.evaluate(() => sessionStorage.getItem("aigp.console.scope"))).toBe("workspace:sample-prod");
  await inspector.getByRole("button", { name: "Deployment lineage deployment:sample-dev", exact: true }).click();
  await expect(inspector).toContainText("source:sample-dev");
  await inspector.getByRole("button", { name: "Close use-case details", exact: true }).focus();
  await expect(inspector.getByRole("button", { name: "Close use-case details", exact: true })).toBeFocused();
  await page.screenshot({ path: testInfo.outputPath("use-case-details.png"), fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  const scan = await new AxeBuilder({ page }).include("main").withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(scan.violations.filter(item => ["critical", "serious"].includes(item.impact ?? ""))).toEqual([]);
  await inspector.getByRole("button", { name: "Select workspace", exact: true }).click();
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem("aigp.console.scope"))).toBe("workspace:sample-dev");
  await expect(page.getByRole("complementary", { name: "Use-case details" })).toHaveCount(0);
  await expect(page.getByRole("tab", { name: "Use cases", exact: true })).toHaveAttribute("aria-selected", "true");
  expect(new URL(page.url()).searchParams.get("marker")).toBe("preserved");
  await page.getByRole("button", { name: "Inspect Sample service in Development", exact: true }).click();
  await inspector.getByRole("button", { name: "Select workspace", exact: true }).click();
  await expect(inspector).toHaveCount(0);
  expect(await page.evaluate(() => sessionStorage.getItem("aigp.console.scope"))).toBe("workspace:sample-dev");
  expect(state.calls.filter(call => call.path === "/v1/execute/fleet").every(call => call.method === "GET" && call.body === null)).toBe(true);
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Use-case filters separate observed activity from registration and retain exact environment identity", async ({ page }) => {
  const state = await portfolioFixture(page);
  await page.goto("/dashboard?dashboard=usecases");
  await expect(page.getByRole("button", { name: "Inspect Sample service in Production", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Inspect Sample service in Production", exact: true }).click();
  await expect(page.getByRole("complementary", { name: "Use-case details" })).toContainText("team:operations");
  await page.getByRole("textbox", { name: "Find a use case", exact: true }).fill("release:sample-dev");
  await expect(page.getByRole("complementary", { name: "Use-case details" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Inspect Sample service in Development", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Inspect Sample service in Production", exact: true })).toHaveCount(0);
  await page.getByRole("textbox", { name: "Find a use case", exact: true }).fill("");
  await page.getByRole("button", { name: /Use-case observation/ }).click();
  await page.getByRole("option", { name: "Observed running", exact: true }).click();
  await expect(page.getByRole("button", { name: "Inspect Sample service in Production", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Inspect Sample service in Development", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: /Use-case observation/ }).click();
  await page.getByRole("option", { name: "No runtime observation", exact: true }).click();
  await expect(page.getByRole("button", { name: "Inspect Sample service in Development", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Inspect Sample service in Production", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: /Use-case environment/ }).click();
  await page.getByRole("option", { name: "environment:prod", exact: true }).click();
  await expect(page.getByRole("button", { name: "Inspect Other service in Production", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Inspect Sample service in Development", exact: true })).toHaveCount(0);
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Use-case details retain authorized Control and Build navigation with exact workspace coordinates", async ({ page }) => {
  const state = await portfolioFixture(page, "administrator");
  await page.goto("/dashboard?dashboard=usecases&marker=preserved");
  await page.getByRole("button", { name: "Inspect Sample service in Development", exact: true }).click();
  const inspector = page.getByRole("complementary", { name: "Use-case details" });
  await expect(inspector.getByRole("button", { name: "Open Control", exact: true })).toBeVisible();
  await inspector.getByRole("button", { name: "Open Build", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Build a system", exact: true })).toBeVisible();
  expect(new URL(page.url()).searchParams.get("application")).toBe("workspace:sample-dev");
  expect(new URL(page.url()).searchParams.get("environment")).toBe("environment:dev");
  expect(new URL(page.url()).searchParams.get("marker")).toBe("preserved");
  expect(new URL(page.url()).searchParams.has("portfolio")).toBe(false);
  await page.goto("/dashboard?dashboard=usecases");
  await page.getByRole("button", { name: "Inspect Sample service in Production", exact: true }).click();
  await inspector.getByRole("button", { name: "Open Control", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Control profiles", exact: true })).toBeVisible();
  expect(new URL(page.url()).searchParams.get("application")).toBe("workspace:sample-prod");
  expect(new URL(page.url()).searchParams.get("environment")).toBe("environment:prod");
  expect(state.calls.some(call => call.path === "/v1/execute/fleet")).toBe(false);
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Portfolio subset filtering clears hidden use-case details and keeps the All use cases view available", async ({ page }) => {
  const state = await portfolioFixture(page);
  await page.goto("/dashboard?dashboard=usecases&marker=preserved");
  await page.getByRole("button", { name: "Inspect Sample service in Development", exact: true }).click();
  await expect(page.getByRole("complementary", { name: "Use-case details" })).toContainText("release:sample-dev");
  await page.getByRole("button", { name: /^Use cases in these dashboards/ }).click();
  await page.getByRole("option", { name: /^Sample service Development/ }).click();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("complementary", { name: "Use-case details" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Inspect Sample service in Development", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Inspect Other service in Production", exact: true })).toBeVisible();
  expect(new URL(page.url()).searchParams.get("portfolio")).toBe("selected");
  expect(new URL(page.url()).searchParams.get("marker")).toBe("preserved");
  await page.getByRole("button", { name: "All use cases", exact: true }).click();
  await expect(page.getByRole("button", { name: "Inspect Sample service in Development", exact: true })).toBeVisible();
  expect(state.calls.some(call => call.path === "/v1/execute/fleet")).toBe(false);
});

test("Builder catalogues do not request fleet data, invent zero activity or offer operational views", async ({ page }) => {
  const state = await portfolioFixture(page, "builder");
  await page.goto("/dashboard?dashboard=usecases");
  await expect(page.getByRole("heading", { name: "Use cases", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Inspect Sample service in Production", exact: true })).toBeVisible();
  await expect(page.getByText("Runtime observations require read access", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("0 observed running", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Inspect Sample service in Production", exact: true }).click();
  const inspector = page.getByRole("complementary", { name: "Use-case details" });
  await expect(inspector.getByRole("button", { name: "Open Build", exact: true })).toBeVisible();
  for (const label of ["Execute", "Fleet", "Observability", "Control"])
    await expect(inspector.getByRole("button", { name: `Open ${label}`, exact: true })).toHaveCount(0);
  await expect(inspector.getByText("release:sample-prod", { exact: true })).toHaveCount(0);
  expect(state.calls.some(call => call.path === "/v1/execute/fleet" || call.path.startsWith("/v1/operations/"))).toBe(false);
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Use-case metadata never combines split action grants into operational authority", async ({ page }) => {
  const state = await portfolioFixture(page, "mixed");
  await page.goto("/dashboard?dashboard=usecases");
  await expect(page.getByRole("heading", { name: "Use cases", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Inspect Sample service in Production", exact: true })).toBeVisible();
  await expect(page.getByText("Runtime observations require read access", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("0 observed running", { exact: true })).toHaveCount(0);
  expect(state.calls.some(call => call.path === "/v1/execute/fleet" || call.path.startsWith("/v1/operations/"))).toBe(false);
});

test("Allocated workspace permission authorizes only its own exact scoped dashboard inventory", async ({ page }) => {
  const state = await portfolioFixture(page, "allocated");
  await page.goto("/dashboard?dashboard=usecases");
  await expect(page.getByRole("button", { name: "Inspect Sample service in Production", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Inspect Sample service in Production", exact: true }).click();
  const inspector = page.getByRole("complementary", { name: "Use-case details" });
  await expect(inspector).toContainText("release:sample-prod");
  await expect(inspector).toContainText("team:operations");
  await expect(inspector.getByRole("button", { name: "Open Fleet", exact: true })).toBeVisible();
  await expect(inspector.getByRole("button", { name: "Open Observability", exact: true })).toBeVisible();
  expect(state.calls.some(call => call.path === "/v1/execute/fleet")).toBe(false);
  const reads = state.calls.filter(call => call.path.startsWith("/v1/operations/"));
  expect(reads.length).toBeGreaterThan(0);
  expect(reads.every(call => {
    const query = new URLSearchParams(call.search);
    return query.get("application_ref") === "workspace:sample-prod" && query.get("environment") === "environment:prod";
  })).toBe(true);
});

test("Equal canonical application coordinates never join scoped inventory across security domains", async ({ page }) => {
  const state = await portfolioFixture(page);
  state.scopes.push({
    safe_ref: "workspace:sample-isolated", application_ref: "application:sample", environment_ref: "environment:prod",
    display_name: "Isolated sample", security_domain_ref: "domain:isolated", scope_type: "application",
    environment: "environment:prod", parent_ref: "environment:prod",
  });
  await page.goto("/dashboard?dashboard=usecases");
  await expect(page.getByRole("heading", { name: "Isolated sample", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Refresh use cases", exact: true })).toBeVisible();
  await expect.poll(() => state.calls.filter(call => call.path === "/v1/operations/dashboard").length).toBeGreaterThan(0);
  await page.getByRole("button", { name: "Inspect Sample service in Production", exact: true }).click();
  const inspector = page.getByRole("complementary", { name: "Use-case details" });
  await expect(inspector).toContainText("release:sample-prod");
  await inspector.getByRole("button", { name: "Close use-case details", exact: true }).click();
  await page.getByRole("button", { name: "Inspect Isolated sample in environment:prod", exact: true }).click();
  await expect(inspector).toContainText("Runtime observations require read access");
  await expect(inspector.getByText("release:sample-prod", { exact: true })).toHaveCount(0);
  await expect(inspector.getByText("No registered deployments were returned for this exact application and environment.", { exact: true })).toHaveCount(0);
  expect(state.calls.filter(call => call.path.startsWith("/v1/operations/")).some(call =>
    new URLSearchParams(call.search).get("application_ref") === "workspace:sample-isolated")).toBe(false);
  expect(state.calls.some(call => call.path === "/v1/execute/fleet")).toBe(false);
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Two authorized scopes with equal canonical coordinates retain their own deployment lineage", async ({ page }) => {
  const state = await portfolioFixture(page);
  const isolated = "workspace:sample-isolated";
  state.scopes.push({
    safe_ref: isolated, application_ref: "application:sample", environment_ref: "environment:prod",
    display_name: "Isolated sample", security_domain_ref: "domain:isolated", scope_type: "application",
    environment: "environment:prod", parent_ref: "environment:prod",
  });
  (state.grants as Record<string, string[]>)["fleet:read"].push(isolated);
  const original = state.fleet[0];
  state.workspaceFleet[isolated] = [{ ...original,
    deployment_ref: "deployment:isolated", review_ref: "review:isolated", candidate_ref: "candidate:isolated",
    system_ref: "system:isolated", release_id: "release:isolated", target_ref: "target:isolated",
    source_revision: "source:isolated", runtime_observation_ref: "observation:isolated",
    runtime_owner_ref: "team:isolated", lineage_refs: ["lineage:isolated"], evidence_refs: ["evidence:isolated"],
    runtime_evidence_refs: ["evidence:runtime-isolated"],
    delivery_setup_snapshot: { ...original.delivery_setup_snapshot, system_ref: "system:isolated", owner_ref: "team:isolated" },
  }];
  await page.goto("/dashboard?dashboard=usecases");
  await page.getByRole("button", { name: "Inspect Isolated sample in environment:prod", exact: true }).click();
  const inspector = page.getByRole("complementary", { name: "Use-case details" });
  await expect(inspector).toContainText("release:isolated");
  await expect(inspector).toContainText("team:isolated");
  await expect(inspector.getByText("release:sample-prod", { exact: true })).toHaveCount(0);
  await inspector.getByRole("button", { name: "Deployment lineage deployment:isolated", exact: true }).click();
  await expect(inspector).toContainText("source:isolated");
  await inspector.getByRole("button", { name: "Close use-case details", exact: true }).click();
  await page.getByRole("button", { name: "Inspect Sample service in Production", exact: true }).click();
  await expect(inspector).toContainText("release:sample-prod");
  await expect(inspector.getByText("release:isolated", { exact: true })).toHaveCount(0);
  expect(state.calls.some(call => call.path === "/v1/execute/fleet")).toBe(false);
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Malformed inventory remains unavailable without invented zero counts and recovers through read-only refresh", async ({ page }) => {
  const state = await portfolioFixture(page);
  state.inventoryPayload = { unexpected_private_payload: "must-not-render" };
  await page.goto("/dashboard?dashboard=usecases");
  await expect(page.getByText(/Deployment inventory returned an invalid response\. Retry loading or contact its owner\./).first()).toBeVisible();
  await expect(page.getByText("Deployment inventory unavailable", { exact: true })).toHaveCount(3);
  await expect(page.getByText("0 registered", { exact: true })).toHaveCount(0);
  await expect(page.getByText("0 observed running", { exact: true })).toHaveCount(0);
  await expect(page.getByText("must-not-render", { exact: true })).toHaveCount(0);
  state.inventoryPayload = undefined;
  await page.getByRole("button", { name: "Retry observations", exact: true }).first().click();
  await expect(page.getByRole("region", { name: "Assigned use cases" }).getByText("1 observed running", { exact: true })).toBeVisible();
  await expect(page.getByText("Deployment inventory unavailable", { exact: true })).toHaveCount(0);
  expect(state.calls.some(call => call.path === "/v1/execute/fleet")).toBe(false);
  expect(state.calls.filter(call => call.path === "/v1/operations/dashboard").every(call =>
    call.method === "GET" && new URLSearchParams(call.search).get("application_ref")?.startsWith("workspace:") && call.body === null)).toBe(true);
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Unavailable deployment inventory stays local to its exact workspace", async ({ page }) => {
  const state = await portfolioFixture(page);
  state.workspaceFleet["workspace:sample-dev"] = { unexpected_private_payload: "must-not-render" };
  await page.goto("/dashboard?dashboard=usecases");
  const development = page.locator(".use-case-environment").filter({
    has: page.getByRole("button", { name: "Inspect Sample service in Development", exact: true }),
  });
  await expect(development.getByText("Deployment inventory unavailable", { exact: true })).toBeVisible();
  await expect(development.getByText("0 registered", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Inspect Sample service in Production", exact: true }).click();
  const inspector = page.getByRole("complementary", { name: "Use-case details" });
  await expect(inspector).toContainText("release:sample-prod");
  await expect(inspector).toContainText("team:operations");
  await expect(inspector.getByText("Deployment inventory unavailable", { exact: true })).toHaveCount(0);
  await expect(page.getByText("must-not-render", { exact: true })).toHaveCount(0);
  expect(state.calls.some(call => call.path === "/v1/execute/fleet")).toBe(false);
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("The portfolio loads authorized operational workspaces independently of the current building workspace", async ({ page }) => {
  const state = await portfolioFixture(page, "mixed-reader");
  await page.goto("/dashboard?dashboard=usecases");
  await page.getByRole("button", { name: "Inspect Other service in Production", exact: true }).click();
  const inspector = page.getByRole("complementary", { name: "Use-case details" });
  await expect(inspector).toContainText("release:other-prod");
  await expect(inspector.getByText("Runtime observations require read access", { exact: true })).toHaveCount(0);
  await expect(inspector.getByText("Select workspace to load deployment inventory", { exact: true })).toHaveCount(0);
  expect(state.calls.some(call => call.path === "/v1/execute/fleet")).toBe(false);
  const reads = state.calls.filter(call => call.path.startsWith("/v1/operations/"));
  expect(reads.length).toBeGreaterThan(0);
  expect(reads.every(call => new URLSearchParams(call.search).get("application_ref") === "workspace:other-prod")).toBe(true);
  await inspector.getByRole("button", { name: "Select workspace", exact: true }).click();
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem("aigp.console.scope"))).toBe("workspace:other-prod");
  await page.getByRole("button", { name: "Inspect Other service in Production", exact: true }).click();
  await expect(inspector).toContainText("release:other-prod");
  await expect(inspector.getByText("Select workspace to load deployment inventory", { exact: true })).toHaveCount(0);
  await expect(page.getByText("1 observed running", { exact: true })).toHaveCount(0);
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});
