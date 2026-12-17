import { expect, test, type Page } from "@playwright/test";
import { mkdirSync, readFileSync } from "node:fs";
import seed from "./seed.json" with { type: "json" };
import type { ControlConfigurationProjection } from "../src/contracts.generated";
import { configurationDraft, configurationFieldGroups } from "../src/controlConfigurationModel";

const application = "application:reference", environment = "environment:reference";
const firstDigest = `sha256:${"a".repeat(64)}`, nextDigest = `sha256:${"b".repeat(64)}`;
const auditDirectory = process.env.AIGP_CONTROL_VISUAL_DIR;
type Call = { method: string; path: string; body: any };

/** Canonical schemas come from the local SDK-backed API; all UI records and writes below are controlled. */
async function fixture(page: Page, editable = true) {
  const response = await page.request.get(`/v1/control/configurations?application_ref=${application}`, {
    headers: { "X-AIGP-Subject": "actor:schema-audit", "X-AIGP-Actions": "*", "X-AIGP-Scopes": "*" },
  });
  expect(response.ok()).toBe(true);
  const projection = await response.json() as ControlConfigurationProjection;
  expect(projection.entries).toHaveLength(29);
  projection.governance_digest = firstDigest;
  projection.configuration_digest = firstDigest;
  projection.identity = {
    provider_kind: "cognito", issuer: "https://identity.audit.invalid/pool-controlled",
    client_ids: ["client:controlled"], required_oauth_scope: "aigp/read", scope_claim: "aigp:scopes",
    security_domain_ref: "domain:controlled", directory_status: "available", directory_reason: "",
    source: "Controlled directory fixture; no AWS invocation", observed_at: new Date().toISOString(),
    management_status: "external-identity-administrator", pool_configuration: { Name: "Controlled pool", MfaConfiguration: "ON" },
    client_configurations: [{ ClientId: "client:controlled", AllowedOAuthFlows: ["code"] }],
    identity_providers: [{ ProviderName: "Controlled enterprise OIDC", ProviderType: "OIDC" }],
    groups: [{ group_ref: "group:administrators", actions: ["governance:manage", "control:read"], scope_refs: [application],
      membership_complete: true, users: [{ user_ref: "user:controlled-admin", enabled: true, status: "CONFIRMED" }] }],
  };
  for (const capability of ["gateway", "identity"]) {
    const entry = projection.entries.find(item => item.capability === capability)!;
    entry.configuration = configurationDraft(entry); entry.version = 1; entry.digest = firstDigest;
    entry.status = "configured"; entry.apply_status = "recorded-for-certification";
    if (capability === "gateway") Object.assign(entry.configuration, { gateway_url: "https://gateway.audit.invalid", target_requests_per_minute: 17 });
    else Object.assign(entry.configuration, { provider: "cognito", allowed_clients: ["client:controlled"] });
  }
  const profile = structuredClone(seed.control_profiles[0]);
  const { schema_version: _schema, profile_id: _id, version: _version, scope_ref: _scope, parent_profile_refs: _parents, ...controls } = profile;
  const state = {
    projection, calls: [] as Call[], mutations: [] as Call[], systems: structuredClone(seed.systems),
    governance: { application_ref: application, controls, version: 1, digest: firstDigest,
      active_control_profile_ref: "control:reference@1", active_control_profile_digest: seed.systems[0].control_profile_digest,
      updated_at: new Date().toISOString(), updated_by_ref: "actor:controlled-admin", enforcement: "binding-and-deployment-gates" },
    proposalCapability: null as string | null, failApply: false, releaseApply: null as (() => void) | null,
    delayApply: false, gatewayRefs: ["resource:controlled-gateway"],
  };
  const setup = {
    system_ref: "system:reference", application_ref: application, version: 1, use_case: "Controlled digest workload",
    owner_ref: "owner:controlled", runtime_ref: "runtime:python@1", sdk_ref: "sdk:aigp@0.2.1",
    orchestration_ref: "orchestration:deterministic@1", identity_ref: "identity:worker@1", budget_profile_ref: null,
    required_gate_refs: ["gate:contracts@1"], evaluation_profile_refs: ["evaluation:reference@1"],
    digest: firstDigest, updated_at: new Date().toISOString(), updated_by_ref: "actor:controlled-builder",
  };
  function ownerRecords() {
    return Object.fromEntries(state.projection.entries.filter(item => item.configuration).map(item => [item.capability, {
      application_ref: application, capability: item.capability, version: item.version, configuration: item.configuration,
      digest: item.digest!, updated_at: new Date().toISOString(), updated_by_ref: "actor:controlled-admin",
    }]));
  }
  await page.route("**/v1/**", async route => {
    const request = route.request(), path = new URL(request.url()).pathname, method = request.method();
    const body = request.postData() ? request.postDataJSON() : null;
    const call = { method, path, body }; state.calls.push(call);
    if (method !== "GET") state.mutations.push(call);
    let result: unknown;
    if (path === "/v1/session") result = { subject: "actor:controlled-admin",
      actions: editable ? ["*"] : ["control:read", "governance:read", "build:read"],
      scope_refs: [application, environment], action_scope_refs: null, console_roles: [editable ? "administrator" : "monitor"],
      visible_sections: ["overview", "control", "build", "dashboard", "releases"] };
    else if (path === "/v1/scopes") result = seed.scopes;
    else if (path === "/v1/control/configurations") result = state.projection;
    else if (path.startsWith("/v1/control/configurations/")) {
      const capability = decodeURIComponent(path.split("/").at(-1)!), entry = state.projection.entries.find(item => item.capability === capability)!;
      if (state.delayApply) await new Promise<void>(resolve => { state.releaseApply = resolve; });
      if (state.failApply || body.expected_version !== entry.version || body.expected_governance_digest !== state.projection.governance_digest)
        return route.fulfill({ status: 409, json: { detail: "Controlled owner configuration changed. Reload before applying." } });
      entry.configuration = body.configuration; entry.version += 1; entry.digest = nextDigest;
      state.projection.governance_digest = nextDigest; state.projection.configuration_digest = nextDigest;
      state.governance.digest = nextDigest; state.governance.version += 1;
      result = state.projection;
    } else if (path === "/v1/control/profiles") result = [profile];
    else if (path === "/v1/enterprise/governance") result = state.governance;
    else if (path === "/v1/build/systems") {
      if (method === "POST") state.systems = [body];
      result = method === "POST" ? body : state.systems;
    } else if (path.startsWith("/v1/build/systems/") && path.endsWith("/setup")) result = {
      setup, selected_system_digest: firstDigest, inherited_controls: state.governance,
      inherited_gateway_refs: state.gatewayRefs, owner_configuration_digest: state.projection.configuration_digest,
      reviewed_owner_configurations: ownerRecords(),
      choices: { runtime_refs: [setup.runtime_ref], sdk_refs: [setup.sdk_ref], orchestration_refs: [setup.orchestration_ref],
        identity_refs: [setup.identity_ref], budget_profile_refs: [], gate_refs: setup.required_gate_refs,
        evaluation_profile_refs: setup.evaluation_profile_refs },
      mandatory_gate_refs: setup.required_gate_refs, mandatory_evaluation_profile_refs: setup.evaluation_profile_refs,
      configuration_status: "registered",
    };
    else if (path === "/v1/build/targets") result = seed.targets;
    else if (path === "/v1/assistant/proposals") result = {
      proposal_ref: "proposal:controlled-owner", section: body.section, application_ref: body.application_ref,
      system_ref: null, system_digest: null, build_setup_digest: null, governance_digest: state.projection.governance_digest,
      control_mode: body.control_mode, control_capability: state.proposalCapability ?? body.control_capability,
      source: "guided", model_ref: null, summary: "Controlled typed owner configuration proposal",
      recommendations: ["Keep inherited authority and review SDK inputs."], proposed_configuration: { target_requests_per_minute: 42 },
      configuration_format: "json", applies_automatically: false, can_apply: editable, required_action: "governance:manage",
      context_digest: firstDigest, observed_at: new Date().toISOString(), limitation: "Controlled fixture; no model invocation.",
    };
    else if (["/v1/build/candidates", "/v1/build/nominations", "/v1/jobs", "/v1/releases", "/v1/execute/fleet",
      "/v1/execute/nominations", "/v1/execute/health", "/v1/execute/promotions", "/v1/execute/deployment-reviews"].includes(path)) result = [];
    else if (path === "/v1/enterprise/retention") result = { preview_digest: firstDigest, keep_per_column: 2, items: [], archived_refs: [] };
    else if (path === "/v1/operations/dashboard") result = { observed_at: new Date().toISOString(), groups: [], fleet: [], health: [], pending_reviews: 0, cost_status: "unavailable", model_status: "unavailable" };
    else return route.fulfill({ status: 404, json: { detail: `Controlled route missing: ${method} ${path}` } });
    return route.fulfill({ json: result });
  });
  return state;
}
async function select(page: Page, label: string, value: string) {
  const button = page.getByRole("button", { name: new RegExp(`^${label}(?: |$)`) });
  await button.click();
  const option = page.getByRole("option", { name: new RegExp(`^${value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?: |$)`) });
  await expect(option).toBeVisible();
  // Scrolling a long Cloudscape menu can reposition its opening popup between
  // mouse-down and mouse-up. Settle placement before selecting, then prove the
  // intended value was committed rather than merely observing a closed menu.
  const popup = page.locator('[data-open="true"]').filter({ has: option });
  await option.scrollIntoViewIfNeeded();
  await expect.poll(() => popup.evaluate(element => element.getAnimations({ subtree: true })
    .filter(animation => animation.pending || animation.playState === "running").length)).toBe(0);
  await option.click();
  await expect(button).toHaveAttribute("aria-expanded", "false");
  await expect(option).not.toBeVisible();
  await expect(button).toContainText(value);
}
async function schemaHelp(page: Page, text: RegExp) {
  const help = page.getByRole("button", { name: "What this tab contains", exact: false });
  await help.click(); await expect(page.getByText(text).first()).toBeVisible();
}
async function screenshot(page: Page, name: string, project: string) {
  if (!auditDirectory) return;
  mkdirSync(auditDirectory, { recursive: true });
  await page.screenshot({ path: `${auditDirectory}/${name}-${project}.png`, fullPage: true });
}
async function navigate(page: Page, label: string) {
  const link = page.locator(".enterprise-navigation").getByRole("link", { name: label, exact: true });
  if (!await link.isVisible()) await page.getByRole("button", { name: "Open navigation", exact: true }).click();
  await link.click();
}

test("Current Control exposes the real IdP, clients, groups, access, users and exact per-tab schema help", async ({ page }, info) => {
  await fixture(page); await page.goto("/control");
  await expect(page.getByText("Configured identity provider", { exact: true })).toBeVisible();
  await expect(page.getByText("https://identity.audit.invalid/pool-controlled", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Provider, pool and client configuration", exact: true }).click();
  await expect(page.getByText(/Controlled enterprise OIDC/)).toBeVisible();
  await page.getByRole("row", { name: /group:administrators/ }).getByRole("radio").check();
  await expect(page.getByText("user:controlled-admin", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "2 action grants", exact: true }).click();
  await expect(page.getByText("governance:manage", { exact: true })).toBeVisible();
  await schemaHelp(page, /Every BaseOidcAuthConfig input/);
  await page.getByRole("tab", { name: "SDK schema", exact: true }).click();
  await schemaHelp(page, /complete BaseOidcAuthConfig JSON schema/);
  await expect(page.getByText("BaseOidcAuthConfig", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Binding and lineage", exact: true }).click();
  await schemaHelp(page, /current application scope, profile references/);
  await expect(page.getByText("Recorded for certification; provider application is not asserted", { exact: true })).toBeVisible();
  expect(await page.locator("main").innerText()).not.toContain("Unknown");
  await expect(page.getByRole("button", { name: /^Apply .* configuration$/ })).toHaveCount(0);
  await screenshot(page, "control-current-identity", info.project.name);
});

test("All 29 blueprint choices and all 432 SDK inputs are discoverable without layout overflow", async ({ page }, info) => {
  test.setTimeout(120_000);
  const state = await fixture(page); await page.goto("/control?view=configure&capability=gateway");
  let count = 0;
  for (const entry of state.projection.entries) {
    await select(page, "Control blueprint", entry.label);
    await expect(page.getByRole("textbox", { name: `${entry.label} SDK configuration`, exact: true })).toBeVisible();
    await page.getByRole("tab", { name: "SDK schema", exact: true }).click();
    const code = page.locator(".bundle-code").filter({ hasText: '"properties"' }).last();
    const schema = JSON.parse(await code.innerText());
    expect(Object.keys(schema.properties)).toEqual(entry.fields.map(field => field.name));
    count += entry.fields.length;
    await page.getByRole("tab", { name: "Configure parameters", exact: true }).click();
    for (const group of configurationFieldGroups(entry.fields)) {
      const toggle = page.getByRole("button", { name: `${group.label} (${group.fields.length})`, exact: true });
      if (await toggle.getAttribute("aria-expanded") === "false") await toggle.click();
    }
    const studio = page.locator(".blueprint-configuration-studio");
    for (const field of entry.fields) {
      const role = field.enum_values.length ? "button" : field.type === "boolean" ? "checkbox" : ["integer", "number"].includes(field.type) ? "spinbutton" : "textbox";
      await expect(studio.getByRole(role, { name: field.enum_values.length ? new RegExp(`^${field.label}(?: |$)`) : field.label, exact: !field.enum_values.length }).first()).toBeVisible();
    }
  }
  expect(count).toBe(432);
  await select(page, "Control blueprint", "Gateway");
  expect(await page.locator(".blueprint-configuration-studio").evaluate(element => {
    const bounds = element.getBoundingClientRect();
    return [...element.children].every(child => { const box = child.getBoundingClientRect(); return box.left >= bounds.left - 1 && box.right <= bounds.right + 1; });
  })).toBe(true);
  await screenshot(page, "control-configure-gateway", info.project.name);
});

test("Typed numeric, boolean, enum and nested JSON fields produce exact CAS payloads only after Apply", async ({ page }) => {
  const state = await fixture(page); await page.goto("/control?view=configure&capability=gateway");
  await page.getByRole("button", { name: /Limits, resilience and cost/ }).click();
  await page.getByRole("spinbutton", { name: "Target Requests Per Minute", exact: true }).fill("34");
  const enabled = page.getByRole("checkbox", { name: "Enabled", exact: true }).first(); await enabled.check();
  await expect(page.getByRole("textbox", { name: "Gateway SDK configuration", exact: true })).toHaveValue(/"target_requests_per_minute": 34/);
  expect(state.mutations).toEqual([]);
  const config = page.getByRole("textbox", { name: "Gateway SDK configuration", exact: true });
  const expected = JSON.parse(await config.inputValue());
  await page.getByRole("button", { name: "Apply gateway configuration", exact: true }).click();
  await expect(page.getByText(/^Configuration recorded for certification/)).toBeVisible();
  expect(state.mutations[0]).toEqual({ method: "PUT", path: "/v1/control/configurations/gateway", body: {
    expected_version: 1, expected_governance_digest: firstDigest, configuration: expected,
  } });
  await select(page, "Control blueprint", "Contracts");
  for (const [label, value] of [["Name", "controlled-boundary"], ["Source", "agent:maker"], ["Target", "tool:lookup"]]) await page.getByRole("textbox", { name: label, exact: true }).fill(value);
  await select(page, "Kind", "agent_to_tool");
  await page.getByRole("button", { name: /Storage and integration/ }).click();
  await page.getByRole("textbox", { name: "Attributes", exact: true }).fill('{"owner":"owner:contracts","trace_required":true}');
  const contract = JSON.parse(await page.getByRole("textbox", { name: "Contracts SDK configuration", exact: true }).inputValue());
  expect(contract).toMatchObject({ name: "controlled-boundary", kind: "agent_to_tool", attributes: { owner: "owner:contracts", trace_required: true } });
  await page.getByRole("button", { name: "Apply contracts configuration", exact: true }).click();
  await expect.poll(() => state.mutations.length).toBe(2);
  expect(state.mutations[1].body).toEqual({ expected_version: 0, expected_governance_digest: nextDigest, configuration: contract });
});

test("Malformed SDK JSON survives view and blueprint switches and cannot be applied", async ({ page }) => {
  const state = await fixture(page); await page.goto("/control?view=configure&capability=gateway");
  const editor = page.getByRole("textbox", { name: "Gateway SDK configuration", exact: true });
  await editor.fill('{"target_requests_per_minute":');
  await expect(page.getByRole("button", { name: "Apply gateway configuration", exact: true })).toBeDisabled();
  await page.getByRole("tab", { name: "Current setup", exact: true }).click();
  await page.getByRole("tab", { name: "Configure controls", exact: true }).click();
  await expect(editor).toHaveValue('{"target_requests_per_minute":');
  await select(page, "Control blueprint", "Identity");
  await select(page, "Control blueprint", "Gateway");
  await expect(editor).toHaveValue('{"target_requests_per_minute":');
  expect(state.mutations).toEqual([]);
});

test("Read-only role inspects actual configuration but cannot apply parameters", async ({ page }) => {
  const state = await fixture(page, false); await page.goto("/control?view=configure&capability=gateway");
  await expect(page.getByRole("textbox", { name: "Gateway SDK configuration", exact: true })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Apply gateway configuration", exact: true })).toBeDisabled();
  expect(state.mutations).toEqual([]);
});

test("Stale configuration CAS keeps the draft and requires explicit reload", async ({ page }) => {
  const state = await fixture(page); await page.goto("/control?view=configure&capability=gateway");
  const editor = page.getByRole("textbox", { name: "Gateway SDK configuration", exact: true });
  const edited = { ...JSON.parse(await editor.inputValue()), target_requests_per_minute: 99 };
  await editor.fill(JSON.stringify(edited, null, 2));
  state.projection.entries.find(item => item.capability === "gateway")!.version += 1;
  state.projection.governance_digest = nextDigest; state.failApply = true;
  await page.getByRole("button", { name: "Apply gateway configuration", exact: true }).click();
  await expect(page.getByText("Controlled owner configuration changed. Reload before applying.", { exact: true })).toBeVisible();
  await expect(editor).toHaveValue(JSON.stringify(edited, null, 2));
  await expect(page.getByRole("button", { name: "Apply gateway configuration", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Reload configuration", exact: true }).click();
  await expect(editor).not.toHaveValue(/"target_requests_per_minute": 99/);
});

test("Late Apply completion cannot replace a new Control workspace draft after navigation", async ({ page }) => {
  const state = await fixture(page); state.delayApply = true;
  await page.goto("/control?view=configure&capability=gateway");
  const editor = page.getByRole("textbox", { name: "Gateway SDK configuration", exact: true });
  await editor.fill(JSON.stringify({ ...JSON.parse(await editor.inputValue()), target_requests_per_minute: 22 }, null, 2));
  await page.getByRole("button", { name: "Apply gateway configuration", exact: true }).click();
  await expect.poll(() => state.releaseApply !== null).toBe(true);
  await navigate(page, "Build");
  await expect(page.getByRole("heading", { name: "Build a system", exact: true })).toBeVisible();
  await navigate(page, "Control");
  await page.getByRole("tab", { name: "Configure controls", exact: true }).click();
  await select(page, "Control blueprint", "Gateway");
  const nextDraft = JSON.stringify({ ...JSON.parse(await editor.inputValue()), target_requests_per_minute: 33 }, null, 2);
  await editor.fill(nextDraft);
  state.releaseApply!();
  await expect.poll(() => state.projection.entries.find(item => item.capability === "gateway")?.configuration?.target_requests_per_minute).toBe(22);
  await expect(editor).toHaveValue(nextDraft);
  await expect(page.getByText(/^Configuration recorded for certification/)).toHaveCount(0);
});

test("Applying SDK configuration invalidates cached Build receipts and preserves exact owner lineage", async ({ page }) => {
  const state = await fixture(page);
  await page.goto("/build?stage=bundle");
  await expect(page.getByRole("heading", { name: "Configuration bundle", exact: true })).toBeVisible();
  const before = state.calls.filter(call => call.path.endsWith("/setup")).length;
  await navigate(page, "Control");
  await page.getByRole("tab", { name: "Configure controls", exact: true }).click();
  await select(page, "Control blueprint", "Gateway");
  const editor = page.getByRole("textbox", { name: "Gateway SDK configuration", exact: true });
  await editor.fill(JSON.stringify({ ...JSON.parse(await editor.inputValue()), target_requests_per_minute: 71 }, null, 2));
  await page.getByRole("button", { name: "Apply gateway configuration", exact: true }).click();
  await expect(page.getByText(/^Configuration recorded for certification/)).toBeVisible();
  await navigate(page, "Build");
  await page.getByRole("button", { name: "Review bundle", exact: true }).click();
  await expect.poll(() => state.calls.filter(call => call.path.endsWith("/setup")).length).toBeGreaterThan(before);
  const promise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download configuration bundle", exact: true }).click();
  const download = await promise, file = await download.path();
  const bundle = JSON.parse(readFileSync(file!, "utf8"));
  expect(bundle.owner_configuration_digest).toBe(nextDigest);
  expect(bundle.reviewed_owner_configurations.gateway.configuration.target_requests_per_minute).toBe(71);
  expect(bundle.certification_state).toBe("requires-exact-candidate-evidence");
});

test("Helper binds exact capability and offers review into a local draft without automatic mutation", async ({ page }) => {
  const state = await fixture(page); await page.goto("/control?view=configure&capability=gateway");
  await page.getByRole("button", { name: "AIGP assistant", exact: true }).click();
  await page.getByRole("textbox", { name: "What would you like to set up?", exact: true }).fill("Set a reviewed gateway target rate of 42.");
  await page.getByRole("button", { name: "Ask assistant", exact: true }).click();
  await expect(page.getByText("Controlled typed owner configuration proposal", { exact: true })).toBeVisible();
  expect(state.mutations).toHaveLength(1);
  expect(state.mutations[0].body).toEqual({ section: "control", application_ref: application, environment, system_ref: null,
    control_mode: "enterprise", control_capability: "gateway", message: "Set a reviewed gateway target rate of 42." });
  await page.getByRole("button", { name: "Review in Control", exact: true }).click();
  const close = page.getByRole("button", { name: "Close AIGP assistant", exact: true });
  if (await close.isVisible()) await close.click();
  await page.getByRole("button", { name: "Review in local draft", exact: true }).click();
  const editor = page.getByRole("textbox", { name: "Gateway SDK configuration", exact: true });
  await expect(editor).toHaveValue(/"target_requests_per_minute": 42/);
  expect(state.mutations).toHaveLength(1);
  const configuration = JSON.parse(await editor.inputValue());
  await page.getByRole("button", { name: "Apply gateway configuration", exact: true }).click();
  await expect.poll(() => state.mutations.length).toBe(2);
  expect(state.mutations[1].body).toEqual({ expected_version: 1, expected_governance_digest: firstDigest, configuration });
});

test("Cross-capability helper proposal cannot enter the selected SDK editor", async ({ page }) => {
  const state = await fixture(page); state.proposalCapability = "identity";
  await page.goto("/control?view=configure&capability=gateway");
  await page.getByRole("button", { name: "AIGP assistant", exact: true }).click();
  await page.getByRole("textbox", { name: "What would you like to set up?", exact: true }).fill("Inspect this gateway.");
  await page.getByRole("button", { name: "Ask assistant", exact: true }).click();
  await expect(page.getByText("Controlled typed owner configuration proposal", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Review in Control", exact: true }).click();
  await expect(page.getByText("The selected Control editor or baseline changed. Request a fresh Control proposal.", { exact: true })).toBeVisible();
  expect(state.mutations).toHaveLength(1);
});

test("Topology edits real capability bindings and routes, saves exact manifest and exports owner/source lineage", async ({ page }, info) => {
  const state = await fixture(page); await page.goto("/build?stage=compose");
  await expect(page.locator(".enterprise-flow-node").filter({ hasText: "resource:controlled-gateway" })).toBeVisible();
  await select(page, "Add to topology", "Tool / capability binding");
  await page.getByRole("textbox", { name: "Registered tool / capability reference", exact: true }).fill("tool:controlled-lookup@1");
  await page.getByRole("button", { name: "Add binding to topology", exact: true }).click();
  const manifest = page.getByRole("textbox", { name: "System manifest", exact: true });
  await expect(manifest).toHaveValue(/tool:controlled-lookup@1/);
  await expect(page.locator(".enterprise-flow-node[data-kind=capability]").filter({ hasText: "tool:controlled-lookup@1" })).toBeVisible();
  const value = JSON.parse(await manifest.inputValue());
  expect(value.agents[0].capability_refs).toContain("tool:controlled-lookup@1");
  expect(value.edges).toEqual(seed.systems[0].edges);
  expect(value.control_profile_digest).toBe(seed.systems[0].control_profile_digest);
  await page.getByRole("button", { name: "Save manifest", exact: true }).click();
  await expect.poll(() => state.mutations.find(item => item.path === "/v1/build/systems")?.body).toEqual(value);
  await page.getByRole("button", { name: "Review bundle", exact: true }).click();
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download configuration bundle", exact: true }).click();
  const downloaded = await downloadPromise, downloadedPath = await downloaded.path();
  const bundle = JSON.parse(readFileSync(downloadedPath!, "utf8"));
  const sourceMap = JSON.parse(bundle.generated_files["aigp-source-map.json"]);
  expect(sourceMap.contracts.find((item: { owner_type: string }) => item.owner_type === "AgentBinding").tool_binding).toBe("capability_refs");
  expect(bundle.reviewed_owner_configurations.gateway.configuration.target_requests_per_minute).toBe(17);
  expect(bundle.generated_files["owner-configurations.json"]).not.toContain("user:controlled-admin");
  await page.getByRole("button", { name: "Compose", exact: true }).click();
  await expect.poll(() => page.locator(".enterprise-topology").evaluate(element => {
    const canvas = element.getBoundingClientRect();
    return [...element.querySelectorAll(".react-flow__node")].every(node => {
      const bounds = node.getBoundingClientRect();
      return bounds.width >= 150 && bounds.left >= canvas.left + 8 && bounds.top >= canvas.top + 8
        && bounds.right <= canvas.right - 8 && bounds.bottom <= canvas.bottom - 8;
    });
  }), { message: "Configured gateway, tools and agents must be framed at a readable initial size" }).toBe(true);
  await screenshot(page, "build-topology", info.project.name);
});

test("Connecting visual ports writes an authorized SystemEdge with exact contracts without changing inherited controls", async ({ page }, info) => {
  const state = await fixture(page); await page.goto("/build?stage=compose");
  await page.getByRole("textbox", { name: "Node reference", exact: true }).fill("agent:controlled-verifier");
  await page.getByRole("button", { name: "Add agent to topology", exact: true }).click();
  const profile = seed.systems[0].agents[0];
  const fields = [
    ["Registry manifest", profile.registry_manifest_ref], ["Prompt bundle", profile.prompt_bundle_ref],
    ["Input contract", profile.input_contract_ref], ["Output contract", profile.output_contract_ref],
    ["Context requirement", profile.context_profile_ref], ["Identity requirement", profile.identity_requirement_ref],
    ["Inference requirement", profile.inference_requirement_ref], ["Runtime requirement", profile.runtime_requirement_ref],
  ];
  for (const [label, value] of fields) await page.getByRole("textbox", { name: label, exact: true }).fill(value);
  await page.locator(".enterprise-topology").scrollIntoViewIfNeeded();
  await page.getByRole("button", { name: "Fit View", exact: true }).click();
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  const source = page.locator('[data-id="agent/agent:digest"] .react-flow__handle.source');
  const target = page.locator('[data-id="agent/agent:controlled-verifier"] .react-flow__handle.target');
  async function expectExposedHandle(handle: typeof source) {
    await expect.poll(() => handle.evaluate(element => {
      const box = element.getBoundingClientRect();
      const hit = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
      return hit === element ? true : {
        target: element.getAttribute("data-nodeid"), box: { x: box.x, y: box.y, width: box.width, height: box.height },
        hit: hit?.getAttribute("data-nodeid"), hitClass: hit?.className,
      };
    }), { message: "The connection handle must be visible and unobstructed before the gesture" }).toBe(true);
  }
  if (info.project.use.hasTouch) {
    // XYFlow's enabled connectOnClick supports real source/target taps on touch devices.
    await source.scrollIntoViewIfNeeded();
    await expectExposedHandle(source);
    await source.tap();
    await expect(source).toHaveClass(/clickconnecting/);
    await target.scrollIntoViewIfNeeded();
    await expectExposedHandle(target);
    await target.tap();
  } else {
    const from = await source.boundingBox(), to = await target.boundingBox();
    expect(from).not.toBeNull(); expect(to).not.toBeNull();
    await expectExposedHandle(source); await expectExposedHandle(target);
    await page.mouse.move(from!.x + from!.width / 2, from!.y + from!.height / 2);
    await page.mouse.down();
    await page.mouse.move(from!.x + from!.width / 2 + 10, from!.y + from!.height / 2, { steps: 2 });
    await expect(page.locator(".react-flow__connection")).toBeVisible();
    const currentTarget = await target.boundingBox();
    await page.mouse.move(currentTarget!.x + currentTarget!.width / 2, currentTarget!.y + currentTarget!.height / 2, { steps: 20 });
    await expect(target).toHaveClass(/valid/);
    await page.mouse.up();
  }
  await expect(page.getByRole("tab", { name: "Connections", exact: true })).toHaveAttribute("aria-selected", "true");
  for (const [label, value] of [["Operation", "verify"], ["Authorization action", "reference:verify"], ["Input contract", "contract:sha256@1"], ["Output contract", "contract:sha256@1"]])
    await page.getByRole("textbox", { name: label, exact: true }).fill(value);
  const manifest = JSON.parse(await page.getByRole("textbox", { name: "System manifest", exact: true }).inputValue());
  expect(manifest.edges).toHaveLength(2);
  expect(manifest.edges[1]).toMatchObject({ source_ref: "agent:digest", target_ref: "agent:controlled-verifier", operation: "verify",
    authorization_action: "reference:verify", input_contract_ref: "contract:sha256@1", output_contract_ref: "contract:sha256@1" });
  expect(manifest.control_profile_digest).toBe(seed.systems[0].control_profile_digest);
  expect(manifest.control_profile_ref).toBe(seed.systems[0].control_profile_ref);
  expect(state.mutations).toEqual([]);
  await page.getByRole("button", { name: "Save manifest", exact: true }).click();
  await expect.poll(() => state.mutations[0]?.body).toEqual(manifest);
});

test("Missing adopter gateway binding is explicit and cannot become an editable fake execution node", async ({ page }) => {
  const state = await fixture(page); state.gatewayRefs = [];
  await page.goto("/build?stage=compose");
  await expect(page.getByText("Gateway configuration required", { exact: true })).toBeVisible();
  await expect(page.getByText("Adopter gateway configuration required · no provisioned endpoint asserted", { exact: true })).toBeVisible();
  const gateway = page.locator(".enterprise-flow-node[data-kind=gateway]");
  await expect(gateway.locator(".react-flow__handle")).not.toHaveClass(/connectable/);
  expect(JSON.parse(await page.getByRole("textbox", { name: "System manifest", exact: true }).inputValue()).agents).toEqual(seed.systems[0].agents);
});
