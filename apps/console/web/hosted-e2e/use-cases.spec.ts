import { expect, type Locator, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { resolve } from "node:path";
import type { AllocatedScopeRef, ConsoleSession, FleetDeployment, ScopeRef } from "../src/contracts.generated";
import { api, check, chooseOption, login, test } from "./helpers";

type AssignedScope = ScopeRef | AllocatedScopeRef;
type Workspace = {
  safeRef: string;
  applicationRef: string;
  environmentRef: string;
  environmentLabel: string;
  domain: string;
  label: string;
  groupLabel: string;
  rows: FleetDeployment[];
  canObserve: boolean;
};
type ObservationFilter = "all" | "running" | "attention" | "registered" | "unobserved";

function granted(principal: ConsoleSession, action: string, refs: string[]) {
  if (!principal.actions.includes(action) && !principal.actions.includes("*")) return false;
  const grants = principal.action_scope_refs
    ? principal.action_scope_refs[action] ?? principal.action_scope_refs["*"] ?? []
    : principal.scope_refs;
  return refs.every(ref => ref && (grants.includes(ref) || grants.includes("*")));
}

// The oracle uses authenticated wire metadata and raw fleet records. It does
// not import the product's portfolio/filter/count functions or invent fixtures.
function assignedWorkspaces(scopes: AssignedScope[], principal: ConsoleSession): Workspace[] {
  expect(new Set(scopes.map(scope => scope.safe_ref)).size, "Hosted scope references are unique").toBe(scopes.length);
  const workspaces = scopes.filter(scope => scope.scope_type === "application").map(scope => {
    const environments = scopes.filter(item => item.scope_type === "environment" && item.security_domain_ref === scope.security_domain_ref);
    const allocated = "application_ref" in scope && "environment_ref" in scope;
    const environment = allocated
      ? environments.find(item => item.safe_ref === scope.environment_ref)
      : environments.find(item => item.safe_ref === scope.parent_ref)
        ?? environments.find(item => item.safe_ref === scope.environment)
        ?? (scope.environment && environments.filter(item => item.environment === scope.environment).length === 1
          ? environments.find(item => item.environment === scope.environment) : undefined);
    const applicationRef = allocated ? scope.application_ref : scope.safe_ref;
    const environmentRef = allocated ? scope.environment_ref : environment?.safe_ref ?? "";
    return {
      safeRef: scope.safe_ref, applicationRef, environmentRef, domain: scope.security_domain_ref,
      environmentLabel: environment?.display_name || environmentRef || "Environment unassigned",
      label: scope.display_name || applicationRef, groupLabel: scope.display_name || applicationRef,
      rows: [] as FleetDeployment[], canObserve: ["fleet:read", "execute:read"].some(action =>
        granted(principal, action, [applicationRef, environmentRef])),
    };
  });
  const groups = new Map<string, Workspace[]>();
  for (const workspace of workspaces) {
    const key = JSON.stringify([workspace.domain, workspace.applicationRef]);
    groups.set(key, [...groups.get(key) ?? [], workspace]);
  }
  return [...groups.values()].flat();
}

function observation(row: FleetDeployment, now: number) {
  if (!row.runtime_observation_ref) return "No runtime observation";
  const expiry = row.runtime_expires_at ? Date.parse(row.runtime_expires_at) : NaN;
  if (!Number.isFinite(expiry) || expiry <= now || row.telemetry_status === "stale") return "Observation expired";
  if (row.runtime_status === "running") return "Observed running";
  if (row.runtime_status === "stopped") return "Observed stopped";
  return "Runtime status unknown";
}

function counts(workspace: Workspace, now: number) {
  const current = workspace.rows.filter(row => row.deployment_status === "current");
  return {
    registered: current.length,
    running: current.filter(row => observation(row, now) === "Observed running").length,
    attention: current.filter(row => row.runtime_status !== "running" || !row.runtime_observation_ref
      || !["healthy", "passed"].includes(row.health_status) || row.telemetry_status !== "fresh"
      || !row.runtime_expires_at || !Number.isFinite(Date.parse(row.runtime_expires_at))
      || Date.parse(row.runtime_expires_at) <= now).length,
    unobserved: current.filter(row => !row.runtime_observation_ref).length,
  };
}

function inspectName(workspace: Workspace) {
  return `Inspect ${workspace.groupLabel} in ${workspace.environmentLabel}`;
}

function matchesSearch(workspace: Workspace, needle: string) {
  const searchable = [workspace.groupLabel, workspace.applicationRef, workspace.domain, workspace.label, workspace.environmentLabel,
    ...workspace.rows.flatMap(row => {
      const setup = row.delivery_setup_snapshot?.application_ref === row.application_ref
        && row.delivery_setup_snapshot.system_ref === row.system_ref ? row.delivery_setup_snapshot : undefined;
      return [row.system_ref, row.release_id, row.target_ref, setup?.use_case ?? "", setup?.owner_ref ?? "", row.runtime_owner_ref ?? ""];
    })];
  return searchable.some(value => value.toLocaleLowerCase().includes(needle.toLocaleLowerCase()));
}

async function expectMetadata(page: Page, inspector: Locator, workspace: Workspace) {
  for (const [field, value] of [
    ["Application", workspace.applicationRef], ["Security domain", workspace.domain],
    ["Environment", workspace.environmentRef || "Environment unassigned"], ["Workspace access", workspace.safeRef],
  ]) {
    const fact = inspector.locator("dl > div").filter({ has: page.locator("dt").filter({ hasText: new RegExp(`^${field}$`) }) });
    await expect(fact.locator("dd")).toHaveText(value);
  }
}

async function expectContext(page: Page, workspace: Workspace) {
  const context = page.locator('[aria-label="Use case context"]');
  await expect(context.locator("strong")).toHaveText(workspace.label);
  await expect(context.locator("small")).toHaveText(workspace.applicationRef);
  await expect(context.getByText(`Environment: ${workspace.environmentLabel}`, { exact: true })).toBeVisible();
  expect(await page.evaluate(() => sessionStorage.getItem("aigp.console.scope"))).toBe(workspace.safeRef);
}

async function expectInspectButtons(catalog: Locator, workspaces: Workspace[]) {
  await expect.poll(async () => catalog.getByRole("button", { name: /^Inspect / }).evaluateAll(
    buttons => buttons.map(button => button.getAttribute("aria-label") ?? "").sort()),
  ).toEqual(workspaces.map(inspectName).sort());
}

test("hosted Use cases join real scope metadata and fleet evidence without implicit workspace switches", async ({ page }) => {
  const requests: { method: string; path: string; search: string }[] = [];
  page.on("request", request => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/v1/"))
      requests.push({ method: request.method(), path: url.pathname, search: url.search });
  });
  await login(page, undefined, true, "/dashboard");
  await expect(page.getByRole("heading", { name: "Choose a dashboard", exact: true })).toBeVisible();
  await expect(page.getByRole("tab", { selected: true })).toHaveCount(0);
  expect(requests.some(request => request.path === "/v1/execute/fleet" || request.path === "/v1/operations/dashboard")).toBe(false);

  const scopesResponse = await api(page, "/v1/scopes"), sessionResponse = await api(page, "/v1/session");
  expect(scopesResponse.status).toBe(200);
  expect(sessionResponse.status).toBe(200);
  expect(Array.isArray(scopesResponse.body)).toBe(true);
  const principal = sessionResponse.body as ConsoleSession;
  const workspaces = assignedWorkspaces(scopesResponse.body as AssignedScope[], principal);
  expect(workspaces.length, "Hosted owner has at least one assigned application workspace").toBeGreaterThan(0);
  const initial = workspaces.find(workspace => workspace.canObserve);
  expect(initial, "Owner has canonical application and environment authority for a native fleet read").toBeDefined();
  // Seed only the browser's selected workspace, using a server-issued exact ref.
  // No authorization, scope metadata, provider response or persisted record changes.
  await page.evaluate(ref => sessionStorage.setItem("aigp.console.scope", ref), initial!.safeRef);
  await page.reload();
  await expect(page.getByRole("heading", { name: "Choose a dashboard", exact: true })).toBeVisible();
  await expectContext(page, initial!);
  expect(requests.some(request => request.path === "/v1/execute/fleet")).toBe(false);

  const fleetRead = page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.pathname === "/v1/execute/fleet" && response.request().method() === "GET" && response.status() === 200;
  });
  await page.getByRole("button", { name: /^Use cases / }).click();
  const fleetResponse = await fleetRead;
  expect(fleetResponse.headers()["cache-control"]).toContain("no-store");
  expect(new URL(fleetResponse.url()).search).toBe("");
  const fleet = await fleetResponse.json() as FleetDeployment[];
  expect(Array.isArray(fleet)).toBe(true);
  expect(new Set(fleet.map(row => row.deployment_ref)).size, "Native fleet contains unique immutable deployment references").toBe(fleet.length);
  for (const workspace of workspaces) {
    const pair = workspaces.filter(item => item.applicationRef === workspace.applicationRef && item.environmentRef === workspace.environmentRef);
    expect(pair.length, "Hosted application/environment ownership is unambiguous").toBe(1);
    expect(workspace.domain, "Hosted workspace retains its server-owned security domain").not.toBe("");
    if (workspace.canObserve)
      workspace.rows = fleet.filter(row => row.application_ref === workspace.applicationRef && row.environment === workspace.environmentRef);
  }
  // A native certified use-case name may label an otherwise unlabelled group.
  for (const workspace of workspaces) {
    const group = workspaces.filter(item => item.applicationRef === workspace.applicationRef && item.domain === workspace.domain);
    const names = [...new Set(group.flatMap(item => item.rows.filter(row => row.deployment_status === "current")
      .flatMap(row => row.delivery_setup_snapshot?.application_ref === row.application_ref
        && row.delivery_setup_snapshot.system_ref === row.system_ref && row.delivery_setup_snapshot.use_case.trim()
        ? [row.delivery_setup_snapshot.use_case.trim()] : [])))];
    if (workspace.groupLabel === workspace.applicationRef && names.length === 1) workspace.groupLabel = names[0];
  }
  const catalog = page.getByRole("region", { name: "Assigned use cases" });
  await expectInspectButtons(catalog, workspaces);
  await expect(page.getByRole("complementary", { name: "Use-case details" })).toHaveCount(0);

  const expectedCounts: { workspace_ref: string; registered: number; observed_running: number; no_runtime_observation: number }[] = [];
  for (const [index, workspace] of workspaces.entries()) {
    const button = catalog.getByRole("button", { name: /^Inspect / }).nth(index);
    await expect(button).toHaveAccessibleName(inspectName(workspace));
    const row = catalog.locator(".use-case-environment").nth(index);
    const now = await page.evaluate(() => Date.now()), expected = counts(workspace, now);
    if (workspace.canObserve) {
      await expect(row.getByText(`${expected.registered} registered`, { exact: true })).toBeVisible();
      await expect(row.getByText(`${expected.running} observed running`, { exact: true })).toBeVisible();
      expectedCounts.push({ workspace_ref: workspace.safeRef, registered: expected.registered,
        observed_running: expected.running, no_runtime_observation: expected.unobserved });
    } else {
      await expect(row.getByText("Runtime observations require read access", { exact: true })).toBeVisible();
      await expect(row.getByText(/^\d+ (registered|observed running)$/)).toHaveCount(0);
    }
    await button.click();
    const inspector = page.getByRole("complementary", { name: "Use-case details" });
    await expectMetadata(page, inspector, workspace);
    await expectContext(page, initial!);
    if (workspace.canObserve) {
      await expect(inspector.locator(".use-case-deployment")).toHaveCount(workspace.rows.length);
      if (!workspace.rows.length)
        await expect(inspector.getByText("No registered deployments were returned for this exact application and environment.", { exact: true })).toBeVisible();
      for (const deployment of workspace.rows) {
        const section = inspector.locator(".use-case-deployment").filter({
          has: page.getByRole("button", { name: `Deployment lineage ${deployment.deployment_ref}`, exact: true }),
        });
        await expect(section.getByText(observation(deployment, now), { exact: true })).toBeVisible();
        for (const ref of [deployment.release_id, deployment.target_ref, deployment.deployed_by_ref])
          await expect(section.getByText(ref, { exact: true }).first()).toBeVisible();
        await section.getByRole("button", { name: `Deployment lineage ${deployment.deployment_ref}`, exact: true }).click();
        for (const ref of [deployment.deployment_ref, deployment.candidate_ref, deployment.review_ref,
          deployment.source_revision, deployment.control_profile_ref])
          await expect(section.getByText(ref, { exact: true }).first()).toBeVisible();
      }
    }
    await inspector.getByRole("button", { name: "Close use-case details", exact: true }).click();
  }
  check("usecases-native-metadata", "usecases-exact-fleet-counts", "usecases-inspect-does-not-switch", "dashboard-no-default");

  const search = page.getByRole("textbox", { name: "Find a use case", exact: true });
  await search.fill(initial!.applicationRef);
  await expectInspectButtons(catalog, workspaces.filter(workspace => matchesSearch(workspace, initial!.applicationRef)));
  await search.fill(`no-assigned-use-case-${randomUUID()}`);
  await expect(catalog.getByText("No assigned use cases match these filters.", { exact: true })).toBeVisible();
  await expectInspectButtons(catalog, []);
  await search.fill("");
  for (const environment of [...new Set(workspaces.map(workspace => workspace.environmentRef).filter(Boolean))]) {
    await chooseOption(page, /Use-case environment/, environment);
    await expectInspectButtons(catalog, workspaces.filter(workspace => workspace.environmentRef === environment));
  }
  await chooseOption(page, /Use-case environment/, "All environments");
  for (const [state, label] of [
    ["running", "Observed running"], ["attention", "Needs attention"],
    ["registered", "Registered deployments"], ["unobserved", "No runtime observation"],
  ] as [Exclude<ObservationFilter, "all">, string][]) {
    await chooseOption(page, /Use-case observation/, label);
    const now = await page.evaluate(() => Date.now());
    await expectInspectButtons(catalog, workspaces.filter(workspace => workspace.canObserve && counts(workspace, now)[state] > 0));
  }
  await chooseOption(page, /Use-case observation/, "All assigned workspaces");
  check("usecases-search", "usecases-environment-filter", "usecases-observation-filters");

  const target = workspaces.find(workspace => workspace.environmentRef !== initial!.environmentRef && workspace.canObserve)
    ?? workspaces.find(workspace => workspace.safeRef !== initial!.safeRef && workspace.canObserve) ?? initial!;
  await catalog.getByRole("button", { name: /^Inspect / }).nth(workspaces.indexOf(target)).click();
  const inspector = page.getByRole("complementary", { name: "Use-case details" });
  await expectMetadata(page, inspector, target);
  await expectContext(page, initial!);
  await inspector.getByRole("button", { name: "Select workspace", exact: true }).click();
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem("aigp.console.scope"))).toBe(target.safeRef);
  await expect(page.getByRole("complementary", { name: "Use-case details" })).toHaveCount(0);
  await expectContext(page, target);
  await expect(page.getByRole("tab", { name: "Use cases", exact: true })).toHaveAttribute("aria-selected", "true");

  const planes: string[] = [];
  for (const [action, name, heading, route] of [
    ["control:read", "Control", "Control profiles", "/control"],
    ["build:read", "Build", "Build a system", "/build"],
    ["execute:read", "Execute", "Agent execution", "/execute"],
  ]) {
    const refs = action === "execute:read" ? [target.safeRef, target.applicationRef, target.environmentRef] : [target.safeRef, target.applicationRef];
    if (!granted(principal, action, refs)) continue;
    await page.getByRole("navigation", { name: "AIGP workspaces" }).getByRole("link", { name, exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`${route}$`));
    await expect(page.getByRole("heading", { name: heading, exact: true })).toBeVisible();
    await expectContext(page, target);
    planes.push(name);
  }
  expect(planes.length, "Hosted owner has cross-plane read access in the explicitly selected workspace").toBeGreaterThan(0);
  await page.goto("/dashboard");
  await expectContext(page, target);
  await expect(page.getByRole("heading", { name: "Choose a dashboard", exact: true })).toBeVisible();
  await expect(page.getByRole("tab", { selected: true })).toHaveCount(0);
  await page.getByRole("button", { name: /^Use cases / }).click();
  await expect(page.getByRole("region", { name: "Assigned use cases" })).toBeVisible();
  for (const width of [1440, 320]) {
    await page.setViewportSize({ width, height: 950 });
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
    await page.screenshot({ path: resolve(process.env.AIGP_CONSOLE_TEST_REPORT!, `../use-cases-${width === 1440 ? "desktop" : "mobile"}.png`), fullPage: true });
  }
  expect(requests.every(request => request.method === "GET")).toBe(true);
  expect(requests.filter(request => request.path === "/v1/execute/fleet").every(request => request.search === "")).toBe(true);
  check("usecases-explicit-workspace", "usecases-persistent-plane-context", "usecases-responsive-read-only");
  test.info().annotations.push({ type: "hosted-use-cases", description: JSON.stringify({
    assigned_workspaces: workspaces.map(workspace => ({ workspace_ref: workspace.safeRef, application_ref: workspace.applicationRef,
      environment_ref: workspace.environmentRef, security_domain_ref: workspace.domain })),
    native_fleet_records: fleet.length, expected_counts: expectedCounts, initial_workspace_ref: initial!.safeRef,
    selected_workspace_ref: target.safeRef, distinct_workspace_switch: target.safeRef !== initial!.safeRef,
    distinct_environment_switch: target.environmentRef !== initial!.environmentRef, cross_plane_views: planes,
    mutations: 0, no_runtime_observation_records: fleet.filter(row => !row.runtime_observation_ref).length,
    scope: "Authenticated deployed Console, native assigned metadata and exact fleet response. Registration is not runtime activity. A single assigned workspace cannot establish a distinct workspace or environment switch.",
  }) });
});
