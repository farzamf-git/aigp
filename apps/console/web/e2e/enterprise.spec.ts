// Control and Build editors e2e (mocked API): reference fields, list widgets and the JSON view stay in step.
import { expect, test, type Page, type Request } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import seed from "./seed.json" with { type: "json" };
import { expectStudioFits } from "./studioLayout";

type Role = "admin" | "builder" | "operator" | "observer";
const application = "application:reference", environment = "environment:reference";
const digest = "sha256:" + "a".repeat(64);

async function openProfileBindings(page: Page) {
  const trigger = page.getByRole("button", { name: "Profile bindings and activation", exact: true });
  await expect(trigger).toBeVisible();
  if (await trigger.getAttribute("aria-expanded") !== "true") await trigger.click();
  await expect(trigger).toHaveAttribute("aria-expanded", "true");
}
async function enterpriseFixture(page: Page, role: Role = "admin") {
  const now = new Date().toISOString();
  const profile = structuredClone(seed.control_profiles[0]);
  const { schema_version: _schema, profile_id: _id, version: _version, scope_ref: _scope, parent_profile_refs: _parents, ...controls } = profile;
  const session = {
    subject: `operator:${role}`,
    actions: role === "admin"
      ? ["control:read", "control:draft", "control:simulate", "control:activate", "governance:read", "governance:manage", "retention:manage", "enterprise:admin", "fleet:read", "releases:read", "evidence:query"]
      : role === "builder"
      ? ["control:read", "governance:read", "build:read", "build:edit", "build:test", "build:submit-ci", "build:nominate", "releases:read"]
      : role === "operator"
      ? ["execute:read", "execute:prepare", "execute:approve", "execute:promote", "fleet:read", "releases:read", "evidence:query"]
      : ["fleet:read", "releases:read", "evidence:query"],
    scope_refs: [application, environment], action_scope_refs: null,
    // 17d4a089 (owner decision 12 Dec) dropped the observer persona; the read-only fleet view is the Execute persona's.
    console_roles: [role === "observer" ? "operator" : role], visible_sections: role === "admin"
      ? ["overview", "control", "fleet", "releases"]
      : role === "builder" ? ["overview", "build", "releases"]
      : role === "operator" ? ["overview", "execute", "fleet", "releases"]
      : ["overview", "fleet", "releases"],
  };
  const candidates = Array.from({ length: 5 }, (_, index) => ({
    candidate_ref: `candidate:enterprise-${index}`, release_id: `release:enterprise-${index}`,
    system_ref: "system:reference", system_digest: digest,
    control_profile_ref: "control:reference@1", control_profile_digest: digest,
    source_revision: `commit:source-${index}`, signature_ref: "signature:enterprise",
    state: "certified", evidence_refs: [], created_at: now, governance_digest: digest,
  }));
  const governance = {
    application_ref: application, version: 0, controls, digest,
    active_control_profile_ref: "control:reference@1", active_control_profile_digest: digest,
    updated_at: now, updated_by_ref: "operator:administrator",
    enforcement: "binding-and-deployment-gates",
  };
  const state = {
    calls: [] as { method: string; path: string; body: any; key?: string }[],
    session, governance, candidates, systems: structuredClone(seed.systems),
    nominations: [] as any[], scopes: [...structuredClone(seed.scopes), structuredClone(seed.scopes[0])],
    fleet: [{
      deployment_ref: "review:enterprise-production", review_ref: "review:enterprise-production",
      candidate_ref: candidates[0].candidate_ref, release_id: candidates[0].release_id,
      system_ref: "system:reference", application_ref: application, environment, target_ref: "target:reference",
      provider: "adopter-provider", agent_refs: ["agent:digest"], source_revision: candidates[0].source_revision,
      system_digest: digest, control_profile_ref: "control:reference@1", control_profile_digest: digest,
      deployed_by_ref: "operator:production", verified_at: now, evidence_refs: ["evidence:production"],
      runtime_status: "unknown", telemetry_status: "unknown", health_status: "unknown",
      runtime_agent_refs: [], runtime_evidence_refs: [], runtime_observation_ref: null,
      runtime_owner_ref: null, runtime_location_ref: null, runtime_source: null,
      runtime_observed_at: null, runtime_expires_at: null, delivery_setup_snapshot: null, setup_snapshot: null,
      deployment_status: "current", health_observed_at: null, freshness_seconds: null,
      lineage_refs: [candidates[0].candidate_ref, "review:enterprise-production", "job:production", "journey:production"],
    }],
  };
  const setup = {
    version: 1, system_ref: "system:reference", application_ref: application,
    use_case: "Reference digest", owner_ref: "owner:reference", runtime_ref: "runtime:python@1",
    sdk_ref: "sdk:aigp@0.2.1", orchestration_ref: "orchestration:deterministic@1", identity_ref: "identity:worker@1",
    budget_profile_ref: null, required_gate_refs: ["gate:contracts@1"], evaluation_profile_refs: ["evaluation:reference@1"],
    digest, updated_at: now, updated_by_ref: "actor:builder",
  };
  let setupView = { setup, choices: {
    runtime_refs: ["runtime:python@1"], sdk_refs: ["sdk:aigp@0.2.1"], orchestration_refs: ["orchestration:deterministic@1"],
    identity_refs: ["identity:worker@1"], budget_profile_refs: [], gate_refs: ["gate:contracts@1", "gate:security@1"],
    evaluation_profile_refs: ["evaluation:reference@1", "evaluation:quality@1"],
  }, selected_system_digest: digest, inherited_controls: state.governance, mandatory_gate_refs: ["gate:contracts@1"],
    mandatory_evaluation_profile_refs: ["evaluation:reference@1"], configuration_status: "registered" };
  await page.route("**/v1/**", async route => {
    const request = route.request(), path = new URL(request.url()).pathname, method = request.method();
    const body = request.postData() ? request.postDataJSON() : null;
    state.calls.push({ method, path, body, key: request.headers()["idempotency-key"] });
    let result: any;
    if (path === "/v1/session") result = state.session;
    else if (path === "/v1/scopes") result = state.scopes;
    else if (path.startsWith("/v1/build/systems/") && path.endsWith("/setup")) {
      if (method === "PUT") {
        if (body.expected_version !== setupView.setup.version) return route.fulfill({ status: 409, json: { detail: "Delivery setup changed. Reload before applying." } });
        const { expected_version: _expected, ...values } = body;
        setupView = { ...setupView, setup: { ...setupView.setup, ...values, version: setupView.setup.version + 1 } };
      }
      result = setupView;
    }
    else if (path === "/v1/enterprise/governance") {
      if (method === "PUT") {
        if (body.expected_version !== state.governance.version)
          return route.fulfill({ status: 409, json: { detail: "Enterprise controls changed. Reload before saving." } });
        state.governance = { ...state.governance, controls: body.controls, version: state.governance.version + 1 };
      }
      result = state.governance;
    } else if (path === "/v1/control/profiles") result = [profile];
    else if (path === "/v1/control/activation") result = seed.control_activations[0];
    else if (path === "/v1/control/configurations") result = { application_ref: application, entries: [],
      governance_digest: digest, configuration_digest: null, identity: { provider_kind: "development", groups: [], client_ids: [], directory_status: "not-configured" } };
    else if (path === "/v1/build/systems") {
      if (method === "POST") state.systems = [body];
      result = method === "POST" ? body : state.systems;
    } else if (path === "/v1/build/targets" || path === "/v1/execute/targets") result = seed.targets;
    else if (path === "/v1/build/candidates" || path === "/v1/execute/candidates") result = state.candidates;
    else if (path === "/v1/build/nominations") {
      if (method === "POST") {
        result = {
          nomination_ref: "nomination:enterprise", ...body, application_ref: application, environment,
          nominated_by_ref: session.subject, nominated_at: now, governance_digest: digest, state: "nominated",
        };
        state.nominations.push(result);
      } else result = state.nominations;
    } else if (path === "/v1/execute/nominations") result = state.nominations;
    else if (path === "/v1/execute/fleet" || path === "/v1/releases/agents") result = state.fleet;
    else if (path === "/v1/operations/dashboard") result = { observed_at: now, groups: [], fleet: state.fleet, health: [], cost_status: "unavailable", model_status: "unavailable", pending_reviews: 0 };
    else if (path === "/v1/releases") result = [{
      version: "0.2.1", distributions: ["aigp-agentic-harness", "aigp-agentic-harness-delivery", "aigp-agentic-harness-testing"],
      source_revision: "commit:sdk-release", signature_ref: "signature:sdk-release", registry: "registry:enterprise", evidence_refs: [],
    }];
    else if (["/v1/jobs", "/v1/execute/health", "/v1/execute/promotions", "/v1/execute/deployment-reviews", "/v1/execute/evidence"].includes(path)) result = [];
    else if (path === "/v1/enterprise/retention") result = { preview_digest: digest, keep_per_column: 2, items: [], archived_refs: [] };
    else if (path.endsWith("/validate")) result = { valid: true, findings: [] };
    else return route.fulfill({ status: 404, json: { detail: `Unknown enterprise test endpoint: ${method} ${path}` } });
    return route.fulfill({ json: result });
  });
  return Object.assign(state, { setupView: () => setupView });
}

async function navigation(page: Page) {
  const nav = page.getByRole("navigation", { name: "Console navigation" });
  const open = page.getByRole("button", { name: "Open navigation", exact: true });
  const home = nav.getByRole("link", { name: "Assistant", exact: true });
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
  await expect.poll(async () => await home.isVisible() || await open.isVisible()).toBe(true);
  if (!await home.isVisible()) await open.click();
  await expect(home).toBeVisible();
  return nav;
}

async function selectOption(page: Page, label: string, value: string) {
  const trigger = page.getByRole("button", { name: new RegExp(`^${label}(?: |$)`) });
  await trigger.click();
  const option = page.getByRole("option", { name: value, exact: true });
  await expect(option).toBeVisible();
  const popup = page.locator('[data-open="true"]').filter({ has: option });
  await expect.poll(() => popup.evaluate(element => element.getAnimations({ subtree: true })
    .filter(animation => animation.pending || animation.playState === "running").length)).toBe(0);
  await option.click();
  await expect(trigger).toHaveAttribute("aria-expanded", "false");
}

test("Every Control reference field, list add-remove action and supported mode reaches its saved baseline or profile payload", async ({ page }) => {
  test.setTimeout(90_000);
  const state = await enterpriseFixture(page);
  const bindings = [
    ["Identity", "identity_profile_ref", false], ["Policies", "policy_profile_refs", true],
    ["Contracts", "contract_profile_refs", true], ["Guardrails", "guardrail_profile_refs", true],
    ["Context", "context_profile_ref", false], ["Rate limits", "rate_limit_profile_refs", true],
    ["FinOps", "finops_profile_ref", false], ["Human review", "hitl_profile_ref", false],
    ["Observability", "observability_profile_ref", false], ["Health", "health_profile_ref", false],
    ["CI verification", "ci_profile_ref", false], ["CD promotion", "cd_profile_ref", false],
    ["Deployment", "deployment_profile_ref", false],
  ] as const;
  const expected: Record<string, string | string[]> = {};
  await page.route("**/v1/control/drafts", async route => {
    const body = route.request().postDataJSON();
    state.calls.push({ method: "POST", path: "/v1/control/drafts", body });
    await route.fulfill({ json: { draft_ref: "draft:all-bindings", revision: 1, manifest: body,
      effective_digest: digest, state: "draft" } });
  });
  await page.goto("/control?view=configure"); await openProfileBindings(page);
  await page.getByRole("button", { name: "Full manifest", exact: true }).click();
  for (const mode of ["Enterprise baseline", "Application profile"]) {
    await page.getByRole("tab", { name: mode, exact: true }).click();
    const full = page.getByRole("textbox", { name: mode === "Enterprise baseline" ? "Universal controls" : "Control manifest", exact: true });
    await expect(full).toHaveValue(/identity_profile_ref/);
    for (const [title, field, multiple] of bindings) {
      await page.getByRole("navigation", { name: "Control capabilities", exact: true }).getByRole("button")
        .filter({ has: page.getByText(title, { exact: true }) }).click();
      const focused = page.getByRole("textbox", { name: `${title} configuration`, exact: true });
      const primary = `profile:${field}:first@2`, secondary = `profile:${field}:second@2`;
      if (multiple) {
        const add = page.getByRole("button", { name: `Add ${title.toLowerCase()} binding`, exact: true });
        if (!JSON.parse(await full.inputValue())[field].length) await add.click();
        await page.getByRole("textbox", { name: `${title} profile reference 1`, exact: true }).fill(primary);
        await add.click();
        await page.getByRole("textbox", { name: `${title} profile reference 2`, exact: true }).fill(secondary);
        await add.click();
        await page.getByRole("textbox", { name: `${title} profile reference 3`, exact: true }).fill("profile:temporary-removed@1");
        await page.getByRole("button", { name: `Remove ${title.toLowerCase()} profile reference 3`, exact: true }).click();
        expected[field] = [primary, secondary];
      } else {
        const input = page.getByRole("textbox", { name: `${title} profile reference`, exact: true });
        await input.fill("");
        expect(JSON.parse(await focused.inputValue())[field]).toBeNull();
        expect(JSON.parse(await full.inputValue())[field]).toBeNull();
        await input.fill(primary);
        expected[field] = primary;
      }
      expect(JSON.parse(await focused.inputValue())[field], `${mode}: focused ${field}`).toEqual(expected[field]);
      expect(JSON.parse(await full.inputValue())[field], `${mode}: full ${field}`).toEqual(expected[field]);
    }
    if (mode === "Enterprise baseline") {
      await page.getByRole("navigation", { name: "Control capabilities", exact: true }).getByRole("button")
        .filter({ has: page.getByText("Policies", { exact: true }) }).click();
      for (const [label, value] of [["Log only", "log_only"], ["Canary", "canary"], ["Enforce", "enforce"]]) {
        const version = state.governance.version;
        await selectOption(page, "Control mode", label);
        expect(JSON.parse(await page.getByRole("textbox", { name: "Policies configuration", exact: true }).inputValue()).mode).toBe(value);
        expect(JSON.parse(await full.inputValue()).mode).toBe(value);
        await page.getByRole("button", { name: "Save universal controls", exact: true }).click();
        await expect(page.getByText("Universal controls saved.", { exact: false })).toBeVisible();
        const saved = state.calls.filter(call => call.method === "PUT" && call.path === "/v1/enterprise/governance").at(-1)!.body;
        expect(saved).toEqual({ application_ref: application, expected_version: version,
          controls: { ...expected, mode: value } });
      }
    } else {
      const original = seed.control_profiles[0];
      await page.getByRole("button", { name: "Create draft", exact: true }).click();
      await expect(page.getByText("Draft saved.", { exact: false })).toBeVisible();
      const saved = state.calls.find(call => call.path === "/v1/control/drafts")!.body;
      expect(saved).toMatchObject(expected);
      expect(saved).toMatchObject({ schema_version: original.schema_version, profile_id: original.profile_id,
        version: original.version + 1, scope_ref: original.scope_ref, parent_profile_refs: original.parent_profile_refs, mode: "enforce" });
      expect(JSON.stringify(saved)).not.toContain("temporary-removed");
    }
  }
  expect(state.calls.filter(call => call.method === "PUT")).toHaveLength(3);
  expect(state.calls.filter(call => call.path === "/v1/control/drafts")).toHaveLength(1);
  expect(state.calls.some(call => call.method !== "GET" && call.path.startsWith("/v1/execute/"))).toBe(false);
});

test("Build list widgets and endpoint-verifier choices update both JSON views and the saved manifest without replacing locked bindings", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  const second = { ...structuredClone(state.systems[0].agents[0]), agent_ref: "agent:second" };
  state.systems[0].agents.push(second);
  await page.goto("/build?stage=compose");
  const full = page.getByRole("textbox", { name: "System manifest", exact: true });
  await expect(full).toHaveValue(/"system_ref"/);
  const original = JSON.parse(await full.inputValue());
  const lists = [
    ["Evaluation", "Evaluation profile references", "evaluation_profile_refs", ["evaluation:audit@2", "evaluation:second@2"]],
    ["Runtime", "Runtime requirement references", "runtime_requirements", ["runtime:audit@2", "runtime:second@2"]],
    ["Boundaries", "Entry boundary references", "entry_boundaries", ["boundary:input", "boundary:alternate"]],
    ["Boundaries", "System output contract references", "output_contract_refs", ["contract:sha256@1", "contract:second-output@2"]],
  ] as const;
  const expected: Record<string, readonly string[]> = {};
  for (const [tab, label, field, values] of lists) {
    await page.getByRole("tab", { name: tab, exact: true }).click();
    const focused = page.getByRole("textbox", { name: `${tab} configuration`, exact: true });
    const widget = page.getByRole("textbox", { name: label, exact: true });
    await widget.fill("");
    expect(JSON.parse(await focused.inputValue())[field]).toEqual([]);
    expect(JSON.parse(await full.inputValue())[field]).toEqual([]);
    await widget.fill(values.join("\n"));
    expect(JSON.parse(await focused.inputValue())[field]).toEqual(values);
    expect(JSON.parse(await full.inputValue())[field]).toEqual(values);
    const revised = [...values, `${values[0]}:focused`];
    await focused.fill(JSON.stringify({ ...JSON.parse(await focused.inputValue()), [field]: revised }, null, 2));
    await expect(widget).toHaveValue(revised.join("\n"));
    expect(JSON.parse(await full.inputValue())[field]).toEqual(revised);
    expected[field] = revised;
  }
  await page.getByRole("tab", { name: "Connections", exact: true }).click();
  const focused = page.getByRole("textbox", { name: "Connections configuration", exact: true });
  await selectOption(page, "Source node", original.agents[0].agent_ref);
  await selectOption(page, "Destination node", second.agent_ref);
  await selectOption(page, "Verifier agent", second.agent_ref);
  expect(JSON.parse(await focused.inputValue()).verifier_agent_ref).toBe(second.agent_ref);
  expect(JSON.parse(await full.inputValue()).edges[0].verifier_agent_ref).toBe(second.agent_ref);
  await selectOption(page, "Verifier agent", "No verifier");
  expect(JSON.parse(await focused.inputValue()).verifier_agent_ref).toBeNull();
  expect(JSON.parse(await full.inputValue()).edges[0].verifier_agent_ref).toBeNull();
  await selectOption(page, "Verifier agent", original.agents[0].agent_ref);
  const edge = { ...original.edges[0], source_ref: original.agents[0].agent_ref,
    target_ref: second.agent_ref, verifier_agent_ref: original.agents[0].agent_ref };
  expect(JSON.parse(await focused.inputValue())).toEqual(edge);
  expect(JSON.parse(await full.inputValue()).edges[0]).toEqual(edge);
  await page.getByRole("button", { name: "Save manifest", exact: true }).click();
  await expect(page.getByText("System manifest saved.", { exact: true })).toBeVisible();
  const saved = state.calls.find(call => call.method === "POST" && call.path === "/v1/build/systems")!.body;
  for (const [field, values] of Object.entries(expected)) expect(saved[field]).toEqual(values);
  expect(saved.edges[0]).toEqual(edge);
  for (const field of ["system_ref", "application_ref", "environment", "control_profile_ref", "control_profile_digest"])
    expect(saved[field]).toBe(original[field]);
  expect(state.calls.some(call => call.method === "PUT" || call.path.startsWith("/v1/execute/"))).toBe(false);
});

test("Maximum iterations preserves numeric and cleared values and shows actual API rejection outside the declared bounds", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  const rejected: any[] = [];
  await page.route("**/v1/build/systems", async route => {
    if (route.request().method() !== "POST") return route.fallback();
    const body = route.request().postDataJSON();
    if (![0, 101].includes(body.edges[0].max_iterations)) return route.fallback();
    rejected.push(body);
    // This bypasses the deterministic browser fixture and reaches the local
    // repo API. Wire validation rejects these values before any work is saved.
    const response = await route.fetch();
    expect(response.status()).toBe(422);
    const result = await response.json();
    expect(result.detail.some((finding: any) => finding.loc.includes("max_iterations"))).toBe(true);
    await route.fulfill({ response });
  });
  await page.goto("/build?stage=compose");
  await page.getByRole("tab", { name: "Connections", exact: true }).click();
  const number = page.getByRole("spinbutton", { name: "Maximum iterations", exact: true });
  const full = page.getByRole("textbox", { name: "System manifest", exact: true });
  const focused = page.getByRole("textbox", { name: "Connections configuration", exact: true });
  const original = JSON.parse(await full.inputValue());
  await number.fill("3");
  expect(JSON.parse(await focused.inputValue()).max_iterations).toBe(3);
  expect(JSON.parse(await full.inputValue()).edges[0].max_iterations).toBe(3);
  await number.fill("");
  expect(JSON.parse(await focused.inputValue()).max_iterations).toBeNull();
  expect(JSON.parse(await full.inputValue()).edges[0].max_iterations).toBeNull();
  for (const value of [0, 101]) {
    await number.fill(String(value));
    const edited = await full.inputValue();
    expect(JSON.parse(await focused.inputValue()).max_iterations).toBe(value);
    expect(JSON.parse(edited).edges[0].max_iterations).toBe(value);
    await page.getByRole("button", { name: "Save manifest", exact: true }).click();
    await expect(page.getByText(new RegExp(`edges\\.0\\.max_iterations: Input should be ${value === 0 ? "greater than or equal to 1" : "less than or equal to 100"}`))).toBeVisible();
    await expect(full).toHaveValue(edited);
    await expect(number).toHaveValue(String(value));
    expect(state.systems[0].edges[0].max_iterations).toBe(original.edges[0].max_iterations);
  }
  await number.fill("3");
  await page.getByRole("button", { name: "Save manifest", exact: true }).click();
  await expect(page.getByText("System manifest saved.", { exact: true })).toBeVisible();
  expect(rejected.map(body => body.edges[0].max_iterations)).toEqual([0, 101]);
  const saved = state.calls.find(call => call.method === "POST" && call.path === "/v1/build/systems")!.body;
  expect(saved.edges[0].max_iterations).toBe(3);
  for (const field of ["system_ref", "application_ref", "environment", "control_profile_ref", "control_profile_digest"])
    expect(saved[field]).toBe(original[field]);
});

test("Control mode switching cannot reset the lock on an unfinished save", async ({ page }) => {
  const state = await enterpriseFixture(page);
  let release!: () => void, observed!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  const dispatched = new Promise<void>(resolve => { observed = resolve; });
  const bodies: any[] = [];
  await page.route("**/v1/enterprise/governance", async route => {
    if (route.request().method() !== "PUT") return route.fallback();
    const body = route.request().postDataJSON(); bodies.push(body); observed(); await gate;
    state.governance = { ...state.governance, controls: body.controls, version: state.governance.version + 1 };
    await route.fulfill({ json: state.governance });
  });
  try {
    await page.goto("/control?view=configure"); await openProfileBindings(page);
    await page.getByRole("navigation", { name: "Control capabilities", exact: true }).getByRole("button")
      .filter({ has: page.getByText("Policies", { exact: true }) }).click();
    await selectOption(page, "Control mode", "Canary");
    await expect(page.getByRole("textbox", { name: "Policies configuration", exact: true })).toHaveValue(/"mode": "canary"/);
    await page.getByRole("button", { name: "Save universal controls", exact: true }).click();
    await dispatched;
    await expect(page.getByRole("tab", { name: "Application profile", exact: true })).toBeDisabled();
    await page.getByRole("tab", { name: "Application profile", exact: true }).evaluate(element => (element as HTMLElement).click());
    await expect(page.getByRole("tab", { name: "Enterprise baseline", exact: true })).toHaveAttribute("aria-selected", "true");
    await expect(page.getByRole("button", { name: /^Control mode / })).toBeDisabled();
    await expect(page.getByRole("button", { name: "Save universal controls", exact: true })).toBeDisabled();
    expect(bodies).toHaveLength(1);
    expect(bodies[0]).toEqual({ application_ref: application, expected_version: 0, controls: { ...state.governance.controls, mode: "canary" } });
    release();
    await expect(page.getByRole("tab", { name: "Application profile", exact: true })).toBeEnabled();
    await expect(page.getByText("Universal controls saved.", { exact: false })).toBeVisible();
  } finally { release(); }
});

test("Build operations keep their system, certified candidate and target inputs locked until completion", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  state.systems.push({ ...structuredClone(state.systems[0]), system_ref: "system:second" });
  let releaseValidation!: () => void, observeValidation!: () => void;
  const validationGate = new Promise<void>(resolve => { releaseValidation = resolve; });
  const validationSent = new Promise<void>(resolve => { observeValidation = resolve; });
  let releaseNomination!: () => void, observeNomination!: () => void;
  const nominationGate = new Promise<void>(resolve => { releaseNomination = resolve; });
  const nominationSent = new Promise<void>(resolve => { observeNomination = resolve; });
  const requests: { path: string; body: any }[] = [];
  await page.route("**/v1/build/systems/*/validate", async route => {
    requests.push({ path: new URL(route.request().url()).pathname, body: route.request().postData() });
    observeValidation(); await validationGate; await route.fulfill({ json: { valid: true, findings: [] } });
  });
  await page.route("**/v1/build/nominations", async route => {
    if (route.request().method() !== "POST") return route.fallback();
    const body = route.request().postDataJSON();
    requests.push({ path: "/v1/build/nominations", body }); observeNomination(); await nominationGate;
    const nomination = { nomination_ref: "nomination:held", ...body, application_ref: application, environment,
      nominated_by_ref: state.session.subject, nominated_at: new Date().toISOString(), governance_digest: digest, state: "nominated" };
    state.nominations.push(nomination); await route.fulfill({ json: nomination });
  });
  try {
    await page.goto("/build?stage=compose");
    await page.getByRole("button", { name: "Validate system", exact: true }).click();
    await validationSent;
    await expect(page.getByRole("button", { name: /^Agent system(?: |$)/ })).toBeDisabled();
    // Candidate/target fields live in Nominate; dispatch locks that entire stage.
    await expect(page.getByRole("navigation", { name: "Build workflow" }).getByRole("button", { name: "Nominate", exact: true })).toBeDisabled();
    await expect(page.getByRole("button", { name: "Submit to CI", exact: true })).toBeDisabled();
    expect(requests[0].path).toBe("/v1/build/systems/system%3Areference/validate");
    releaseValidation();
    await expect(page.getByText("System validation passed.", { exact: false })).toBeVisible();
    await page.getByRole("navigation", { name: "Build workflow" }).getByRole("button", { name: "Nominate", exact: true }).click();
  await page.getByRole("button", { name: "Nominate for execution", exact: true }).click();
    await nominationSent;
    for (const name of ["Agent system", "Certified candidate", "Nomination target"])
      await expect(page.getByRole("button", { name: new RegExp(`^${name}(?: |$)`) })).toBeDisabled();
    expect(requests[1].body).toEqual({ candidate_ref: "candidate:enterprise-0", target_ref: "target:reference" });
    releaseNomination();
    await expect(page.getByText("Nominated for execution", { exact: true })).toBeVisible();
    await selectOption(page, "Agent system", "system:second");
    await expect(page.getByRole("navigation", { name: "Build workflow" }).getByRole("button", { name: "Nominate", exact: true })).toHaveAttribute("aria-current", "step");
    await page.getByRole("navigation", { name: "Build workflow" }).getByRole("button", { name: "Compose", exact: true }).click();
    await expect(page.getByRole("textbox", { name: "System manifest", exact: true })).toHaveValue(/"system_ref": "system:second"/);
    await expect(page.getByText("System validation passed.", { exact: false })).toHaveCount(0);
    expect(requests).toHaveLength(2);
  } finally { releaseValidation(); releaseNomination(); }
});

test("Build graph editing propagates agent profiles, connection contracts and verifier dependencies to the saved manifest", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  await page.goto("/build?stage=compose");
  const manifest = page.getByRole("textbox", { name: "System manifest", exact: true });
  await expect(manifest).toHaveValue(/"system_ref"/);
  const original = JSON.parse(await manifest.inputValue());
  await page.getByRole("button", { name: "Remove selected agent", exact: true }).click();
  await expect(page.getByText("Remove this agent's connections and verifier bindings before removing the agent.", { exact: true })).toBeVisible();
  expect(JSON.parse(await manifest.inputValue()).agents).toHaveLength(original.agents.length);
  await page.getByRole("button", { name: "Add agent", exact: true }).click();
  const addedRef = JSON.parse(await manifest.inputValue()).agents.at(-1).agent_ref;
  const values = {
    registry_manifest_ref: ["Registry manifest", "registry:audit@1"], prompt_bundle_ref: ["Prompt bundle", "prompt:audit@1"],
    input_contract_ref: ["Input contract", "contract:input@1"], output_contract_ref: ["Output contract", "contract:output@1"],
    context_profile_ref: ["Context requirement", "context:audit@1"], identity_requirement_ref: ["Identity requirement", "identity:audit@1"],
    inference_requirement_ref: ["Inference requirement", "inference:audit@1"], runtime_requirement_ref: ["Runtime requirement", "runtime:audit@1"],
    memory_profile_ref: ["Memory profile", "memory:audit@1"],
  };
  for (const [label, value] of Object.values(values)) await page.getByRole("textbox", { name: label, exact: true }).fill(value);
  await page.getByRole("textbox", { name: "Agent capability references", exact: true }).fill("tool:audit@1\ntool:second@1");
  await page.getByRole("tab", { name: "Connections", exact: true }).click();
  await page.getByRole("button", { name: "Add connection", exact: true }).click();
  const edgeRef = JSON.parse(await manifest.inputValue()).edges.at(-1).edge_ref;
  for (const [label, value] of [["Operation", "audit"], ["Authorization action", "reference:audit"],
    ["Input contract", "contract:input@1"], ["Output contract", "contract:output@1"], ["Termination condition", "termination:audit@1"]])
    await page.getByRole("textbox", { name: label, exact: true }).fill(value);
  await page.getByRole("spinbutton", { name: "Maximum iterations", exact: true }).fill("3");
  await page.getByRole("textbox", { name: "Connection context fields", exact: true }).fill("request.id\nsubject.id");
  await selectOption(page, "Verifier agent", addedRef);
  await page.getByRole("button", { name: "Save manifest", exact: true }).click();
  await expect(page.getByText("System manifest saved.", { exact: true })).toBeVisible();
  const request = state.calls.find(call => call.method === "POST" && call.path === "/v1/build/systems")!.body;
  const added = request.agents.find((agent: any) => agent.agent_ref === addedRef);
  for (const [field, [, value]] of Object.entries(values)) expect(added[field]).toBe(value);
  expect(added.capability_refs).toEqual(["tool:audit@1", "tool:second@1"]);
  expect(request.edges.find((edge: any) => edge.edge_ref === edgeRef)).toMatchObject({
    operation: "audit", authorization_action: "reference:audit", input_contract_ref: "contract:input@1",
    output_contract_ref: "contract:output@1", max_iterations: 3, termination_condition_ref: "termination:audit@1",
    verifier_agent_ref: addedRef, context_fields: ["request.id", "subject.id"],
  });
  expect(request.control_profile_ref).toBe(original.control_profile_ref);
  expect(request.control_profile_digest).toBe(original.control_profile_digest);
  await expect(page.getByText("System manifest saved.", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Agents", exact: true }).click();
  await page.getByRole("button", { name: `Select agent ${addedRef}`, exact: true }).click();
  await page.getByRole("button", { name: "Remove selected agent", exact: true }).click();
  await expect(page.getByText("Remove this agent's connections and verifier bindings before removing the agent.", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Connections", exact: true }).click();
  await page.getByRole("button", { name: "Remove selected connection", exact: true }).click();
  await page.getByRole("tab", { name: "Agents", exact: true }).click();
  await page.getByRole("button", { name: "Remove selected agent", exact: true }).click();
  expect(JSON.parse(await manifest.inputValue()).agents).toHaveLength(original.agents.length);
  expect(JSON.parse(await manifest.inputValue()).edges).toHaveLength(original.edges.length);
  await expect(page.locator(".react-flow__node")).toHaveCount(original.agents.length + original.entry_boundaries.length + 1 + new Set(original.agents.flatMap((agent: any) => agent.capability_refs)).size);
});

test("Fleet setup details request their job lineage only after the selected row is expanded", async ({ page }) => {
  const state = await enterpriseFixture(page, "observer");
  await page.route("**/v1/jobs/**", async route => {
    const path = new URL(route.request().url()).pathname;
    state.calls.push({ method: "GET", path, body: null });
    await route.fulfill({ json: path.endsWith("/events") ? [] : {
      job_ref: "job:production", state: "succeeded", kind: "deployment-execute", journey_ref: "journey:production",
      scope_ref: application, updated_at: new Date().toISOString(), evidence_refs: [],
    } });
  });
  await page.goto("/fleet");
  await expect(page).toHaveURL(/dashboard\?dashboard=fleet/);
  await page.getByRole("button", { name: "Registered deployment inventory", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Dashboards", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Inspect setup and lineage", exact: true })).toBeVisible();
  expect(state.calls.some(call => call.path.startsWith("/v1/jobs/"))).toBe(false);
  await page.getByRole("button", { name: "Inspect setup and lineage", exact: true }).click();
  await expect(page.getByText("succeeded", { exact: true })).toBeVisible();
  expect(state.calls.some(call => call.path === "/v1/jobs/job%3Aproduction")).toBe(true);
  expect(state.calls.some(call => call.path === "/v1/execute/evidence")).toBe(false);
});

test("Fleet keeps duplicate deployment references distinct across use cases and inspects only the chosen job lineage", async ({ page }) => {
  const state = await enterpriseFixture(page, "observer"), other = "application:other";
  state.scopes.push({ ...structuredClone(seed.scopes[1]), safe_ref: other, display_name: "Other application" });
  state.session.scope_refs.push(other);
  const original = state.fleet[0];
  Object.assign(original, { delivery_setup_snapshot: state.setupView().setup });
  state.fleet.push({ ...original, application_ref: other, system_ref: "system:other",
    source_revision: "commit:other-source", deployed_by_ref: "operator:other",
    lineage_refs: ["candidate:other", "review:other", "job:other"],
    delivery_setup_snapshot: { ...state.setupView().setup, application_ref: other, system_ref: "system:other", use_case: "Other service", sdk_ref: "sdk:aigp@0.3.0" },
  } as typeof original);
  const reads: { application: string | null; environment: string | null }[] = [];
  await page.route("**/v1/operations/dashboard?**", async route => {
    const url = new URL(route.request().url()), selected = url.searchParams.get("application_ref");
    reads.push({ application: selected, environment: url.searchParams.get("environment") });
    await route.fulfill({ json: { observed_at: new Date().toISOString(), groups: [],
      fleet: state.fleet.filter(row => row.application_ref === selected), health: [],
      cost_status: "unavailable", model_status: "unavailable", pending_reviews: 0 } });
  });
  await page.route("**/v1/jobs/**", async route => {
    const path = new URL(route.request().url()).pathname;
    state.calls.push({ method: "GET", path, body: null });
    await route.fulfill({ json: path.endsWith("/events") ? [] : {
      job_ref: "job:other", state: "succeeded", kind: "deployment-execute", journey_ref: "journey:other",
      scope_ref: other, updated_at: new Date().toISOString(), evidence_refs: [],
    } });
  });
  await page.goto("/dashboard?dashboard=fleet");
  await page.getByRole("button", { name: "Registered deployment inventory", exact: true }).click();
  const table = page.getByRole("table").filter({ has: page.getByRole("columnheader", { name: "System / agents", exact: true }) });
  await expect(table.getByRole("row")).toHaveCount(3);
  await expect(table.getByText("operator:other", { exact: true })).toBeVisible();
  await expect(table.getByText("commit:source-0", { exact: true }).first()).toBeVisible();
  await expect(table.getByText("commit:other-source", { exact: true }).first()).toBeVisible();
  const row = table.getByRole("row").filter({ has: page.getByText("system:other", { exact: true }) });
  expect(state.calls.some(call => call.path.startsWith("/v1/jobs/"))).toBe(false);
  await row.getByRole("button", { name: "Inspect setup and lineage", exact: true }).click();
  await expect(row.getByText("succeeded", { exact: true })).toBeVisible();
  await row.getByRole("button", { name: "Certified delivery choices", exact: true }).click();
  await expect(row.getByText("sdk:aigp@0.3.0", { exact: true })).toBeVisible();
  await expect(row.getByText("Other service", { exact: true })).toBeVisible();
  expect(state.calls.some(call => call.path === "/v1/jobs/job%3Aother")).toBe(true);
  expect(state.calls.some(call => call.path.includes("job%3Aproduction"))).toBe(false);
  expect(state.calls.some(call => call.path === "/v1/execute/fleet")).toBe(false);
  expect(reads.every(read => [application, other].includes(read.application ?? "") && read.environment === environment)).toBe(true);
  await expect.poll(() => new Set(reads.map(read => read.application)).size).toBe(2);
});

test("Console navigation admits concurrent workspace reads one at a time", async ({ page }) => {
  const state = await enterpriseFixture(page);
  const active = new Set<string>();
  let maximum = 0;
  page.on("request", request => {
    if (!new URL(request.url()).pathname.startsWith("/v1/")) return;
    active.add(request.url()); maximum = Math.max(maximum, active.size);
  });
  const finished = (request: Request) => { active.delete(request.url()); };
  page.on("requestfinished", finished);
  page.on("requestfailed", finished);
  await page.goto("/control?view=configure");
  await openProfileBindings(page);
  await expect(page.getByRole("textbox", { name: "Identity configuration", exact: true })).toBeVisible();
  expect(state.calls.length).toBeGreaterThan(3);
  expect(maximum).toBe(1);
  expect(state.calls.every(call => call.method === "GET")).toBe(true);
});

test("Pending Cognito callback blocks duplicate sign-in and returns once to its clean bookmark", async ({ page }) => {
  const state = await enterpriseFixture(page);
  const authority = "https://callback.audit.example", clientId = "console-callback-audit";
  await page.route("**/runtime-config.json", route => route.fulfill({ json: {
    mode: "oidc", provider: "cognito", version: "0.4.0", authority, clientId,
    authorizationEndpoint: `${authority}/oauth2/authorize`, tokenEndpoint: `${authority}/oauth2/token`,
  } }));
  let authorizations = 0, exchanges = 0, nonce: string | null = null;
  let release!: () => void, observed!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  const sent = new Promise<void>(resolve => { observed = resolve; });
  await page.route(`${authority}/oauth2/authorize?**`, async route => {
    authorizations++;
    const url = new URL(route.request().url());
    nonce = url.searchParams.get("nonce");
    const destination = new URL(url.searchParams.get("redirect_uri")!);
    destination.searchParams.set("state", url.searchParams.get("state")!);
    destination.searchParams.set("code", "controlled-once-code");
    await route.fulfill({ status: 302, headers: { location: destination.toString() } });
  });
  await page.route(`${authority}/oauth2/token`, async route => {
    exchanges++;
    expect(route.request().postData()).toContain("code=controlled-once-code");
    observed(); await gate;
    const issued = Math.floor(Date.now() / 1000);
    const claims = { iss: authority, aud: clientId, sub: "operator:admin", name: "Controlled Administrator",
      iat: issued, exp: issued + 3600, ...(nonce ? { nonce } : {}) };
    const idToken = `${Buffer.from(JSON.stringify({ alg: "none", typ: "JWT" })).toString("base64url")}.${Buffer.from(JSON.stringify(claims)).toString("base64url")}.audit`;
    await route.fulfill({ headers: { "access-control-allow-origin": "*" }, json: {
      access_token: "controlled-callback-token", token_type: "Bearer", scope: "openid email profile",
      expires_in: 3600, id_token: idToken,
    } });
  });
  await page.route(`${authority}/oauth2/userInfo`, route => route.fulfill({
    headers: { "access-control-allow-origin": "*" }, json: { sub: "operator:admin", name: "Controlled Administrator" },
  }));
  try {
    await page.goto("/releases?view=harnesses#ownership");
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await sent;
    await expect(page.getByRole("status").filter({ hasText: "Completing sign-in…" })).toBeVisible();
    const signIn = page.getByRole("button", { name: "Sign in", exact: true });
    await expect(signIn).toBeDisabled();
    expect(state.calls).toEqual([]);
    expect(exchanges).toBe(1);
    expect(authorizations).toBe(1);
    release();
    await expect(page).toHaveURL(/\/releases\?view=harnesses#ownership$/);
    await expect(page.locator("#console-header")).toBeVisible();
    expect(exchanges).toBe(1);
    expect(authorizations).toBe(1);
    expect(new URL(page.url()).searchParams.has("code")).toBe(false);
  } finally { release(); }
});

test("Console runtime version is labelled accurately and retains the release destination", async ({ page }) => {
  await enterpriseFixture(page);
  const authority = "https://version.audit.example", clientId = "console-version-audit";
  const issued = Math.floor(Date.now() / 1000);
  await page.addInitScript(({ authority, clientId, issued }) => {
    sessionStorage.setItem(`oidc.user:${authority}:${clientId}`, JSON.stringify({
      access_token: "controlled-version-token", token_type: "Bearer", scope: "openid",
      expires_at: issued + 3600, profile: { sub: "operator:admin", name: "Controlled Administrator" },
    }));
  }, { authority, clientId, issued });
  await page.route("**/runtime-config.json", route => route.fulfill({ json: {
    mode: "oidc", version: "0.4.0", authority, clientId,
    authorizationEndpoint: `${authority}/oauth2/authorize`, tokenEndpoint: `${authority}/oauth2/token`,
  } }));
  await page.goto("/");
  await expect(page.locator("#console-header")).toBeVisible();
  expect(await page.locator("#console-header").textContent()).not.toContain("SDK 0.4.0");
  if (!await page.getByRole("link", { name: "Console 0.4.0", exact: true }).isVisible())
    await page.getByRole("button", { name: "More options", exact: true }).click();
  const version = page.getByRole("link", { name: "Console 0.4.0", exact: true });
  await expect(version).toBeVisible();
  await expect(version).toHaveAttribute("href", "/releases");
});

test("Same-subject OIDC renewal refreshes changed grants while preserving unsaved Control text", async ({ page }) => {
  const state = await enterpriseFixture(page);
  const authority = "https://identity.audit.example", clientId = "console-audit";
  const time = new Date(), issued = Math.floor(time.getTime() / 1000);
  const jwt = (claims: Record<string, unknown>) =>
    `${Buffer.from(JSON.stringify({ alg: "none", typ: "JWT" })).toString("base64url")}.${Buffer.from(JSON.stringify(claims)).toString("base64url")}.audit`;
  const idToken = jwt({ iss: authority, aud: clientId, sub: "operator:admin", iat: issued, exp: issued + 3600 });
  await page.clock.install({ time });
  await page.addInitScript(({ authority, clientId, idToken, issued }) => {
    sessionStorage.setItem(`oidc.user:${authority}:${clientId}`, JSON.stringify({
      id_token: idToken, access_token: "controlled-initial-token", refresh_token: "controlled-refresh-token",
      token_type: "Bearer", scope: "openid email profile", expires_at: issued + 75,
      profile: { sub: "operator:admin", name: "Controlled Administrator" },
    }));
  }, { authority, clientId, idToken, issued });
  await page.route("**/runtime-config.json", route => route.fulfill({ json: {
    mode: "oidc", version: "0.2.1", authority, clientId,
    authorizationEndpoint: `${authority}/oauth2/authorize`, tokenEndpoint: `${authority}/oauth2/token`,
  } }));
  let renewals = 0;
  await page.route(`${authority}/oauth2/token`, async route => {
    renewals++;
    expect(route.request().postData()).toContain("grant_type=refresh_token");
    state.session.actions = state.session.actions.filter(action => action !== "governance:manage");
    await route.fulfill({ headers: { "access-control-allow-origin": "*" }, json: {
      access_token: "controlled-renewed-token", refresh_token: "controlled-next-refresh-token",
      token_type: "Bearer", scope: "openid email profile", expires_in: 3600, id_token: idToken,
    } });
  });
  await page.goto("/control?view=configure"); await openProfileBindings(page);
  const editor = page.getByRole("textbox", { name: "Identity configuration", exact: true });
  await expect(editor).toHaveValue(/ref/);
  const unsaved = "{unsaved controlled renewal edit";
  await editor.fill(unsaved);
  const reads = state.calls.filter(call => call.path === "/v1/session").length;
  await page.clock.fastForward(20_000);
  await expect.poll(() => renewals).toBe(1);
  await expect.poll(() => state.calls.filter(call => call.path === "/v1/session").length).toBeGreaterThan(reads);
  await expect(editor).toHaveValue(unsaved);
  await expect(editor).toBeDisabled();
  await expect(page.getByRole("button", { name: "Save universal controls", exact: true })).toBeDisabled();
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Held Cognito sign-out clears workspace immediately and late renewal cannot reopen the console", async ({ page }) => {
  await enterpriseFixture(page);
  const authority = "https://logout.audit.example", clientId = "console-logout-audit";
  const time = new Date(), issued = Math.floor(time.getTime() / 1000);
  const idToken = `${Buffer.from(JSON.stringify({ alg: "none", typ: "JWT" })).toString("base64url")}.${Buffer.from(JSON.stringify({
    iss: authority, aud: clientId, sub: "operator:admin", iat: issued, exp: issued + 3600,
  })).toString("base64url")}.audit`;
  await page.clock.install({ time });
  await page.addInitScript(({ authority, clientId, idToken, issued }) => {
    if (sessionStorage.getItem("audit.logout.seeded")) return;
    sessionStorage.setItem("audit.logout.seeded", "true");
    sessionStorage.setItem("aigp.console.scope", "application:reference");
    sessionStorage.setItem("aigp.console.access_token", "controlled-legacy-marker");
    sessionStorage.setItem(`oidc.user:${authority}:${clientId}`, JSON.stringify({
      id_token: idToken, access_token: "controlled-initial-token", refresh_token: "controlled-refresh-token",
      token_type: "Bearer", scope: "openid email profile", expires_at: issued + 75,
      profile: { sub: "operator:admin", name: "Controlled Administrator" },
    }));
  }, { authority, clientId, idToken, issued });
  await page.route("**/runtime-config.json", route => route.fulfill({ json: {
    mode: "oidc", provider: "cognito", version: "0.2.1", authority, clientId,
    authorizationEndpoint: `${authority}/oauth2/authorize`, tokenEndpoint: `${authority}/oauth2/token`,
    logoutEndpoint: `${authority}/logout`,
  } }));
  let releaseRenewal!: () => void, observeRenewal!: () => void, releaseRevoke!: () => void, observeRevoke!: () => void;
  let releaseRedirect!: () => void, observeRedirect!: () => void;
  const renewalGate = new Promise<void>(resolve => { releaseRenewal = resolve; });
  const renewalSent = new Promise<void>(resolve => { observeRenewal = resolve; });
  const revokeGate = new Promise<void>(resolve => { releaseRevoke = resolve; });
  const revokeSent = new Promise<void>(resolve => { observeRevoke = resolve; });
  const redirectGate = new Promise<void>(resolve => { releaseRedirect = resolve; });
  const redirectSent = new Promise<void>(resolve => { observeRedirect = resolve; });
  let returnTo = "";
  let closing = false;
  const lateApiRequests: string[] = [];
  page.on("request", request => {
    if (closing && new URL(request.url()).pathname.startsWith("/v1/")) lateApiRequests.push(request.url());
  });
  await page.route(`${authority}/oauth2/token`, async route => {
    expect(route.request().postData()).toContain("grant_type=refresh_token");
    observeRenewal(); await renewalGate;
    await route.fulfill({ headers: { "access-control-allow-origin": "*" }, json: {
      access_token: "controlled-renewed-token", refresh_token: "controlled-next-refresh-token",
      token_type: "Bearer", scope: "openid email profile", expires_in: 3600, id_token: idToken,
    } });
  });
  await page.route(`${authority}/oauth2/revoke`, async route => {
    expect(route.request().postData()).toContain("token_type_hint=refresh_token");
    observeRevoke(); await revokeGate;
    await route.fulfill({ headers: { "access-control-allow-origin": "*" }, json: {} });
  });
  await page.route(`${authority}/logout?**`, async route => {
    const url = new URL(route.request().url());
    expect(url.searchParams.get("client_id")).toBe(clientId);
    expect(url.searchParams.get("logout_uri")).toBe(returnTo);
    observeRedirect(); await redirectGate;
    await route.fulfill({ status: 302, headers: { location: returnTo } });
  });
  try {
    await page.goto("/");
    returnTo = new URL(page.url()).origin + "/";
    await expect(page.getByRole("heading", { name: "Assistant", exact: true })).toBeVisible();
    const account = page.getByRole("button", { name: /^Account menu / });
    if (!await account.isVisible()) await page.getByRole("button", { name: "More options", exact: true }).click();
    await expect(account).toHaveAccessibleName("Account menu Controlled Administrator");
    const headerScan = await new AxeBuilder({ page }).include("#console-header")
      .include('[aria-label="Account menu Controlled Administrator"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
    expect(headerScan.violations.filter(item => ["critical", "serious"].includes(item.impact ?? ""))).toEqual([]);
    await page.clock.fastForward(20_000);
    await renewalSent;
    await account.click();
    await page.getByText("Sign out", { exact: true }).click();
    await revokeSent;
    closing = true;
    await expect(page.getByRole("status").filter({ hasText: "Signing out…" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Sign in", exact: true })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /^Authorized scope/ })).toHaveCount(0);
    expect(await page.evaluate(() => sessionStorage.getItem("aigp.console.scope"))).toBeNull();
    expect(await page.evaluate(() => sessionStorage.getItem("aigp.console.access_token"))).toBeNull();
    const key = `oidc.user:${authority}:${clientId}`;
    expect(await page.evaluate(key => sessionStorage.getItem(key), key)).not.toBeNull();
    releaseRenewal();
    // The late real UserManager event is processed while revocation is held.
    // Its credentials must be removed and its UserLoaded must not set ready.
    await expect.poll(() => page.evaluate(key => sessionStorage.getItem(key), key)).toBeNull();
    await expect(page.getByRole("status").filter({ hasText: "Signing out…" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Assistant", exact: true })).toHaveCount(0);
    expect(lateApiRequests).toEqual([]);
    releaseRevoke(); await redirectSent;
    expect(lateApiRequests).toEqual([]);
    closing = false;
    releaseRedirect();
    await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible();
    expect(await page.evaluate(() => sessionStorage.getItem("aigp.console.scope"))).toBeNull();
    expect(await page.evaluate(key => sessionStorage.getItem(key), key)).toBeNull();
  } finally { releaseRenewal(); releaseRevoke(); releaseRedirect(); }
});

test("Explicit application parents choose the correct workspace when environment names collide", async ({ page }) => {
  const state = await enterpriseFixture(page, "observer");
  const assigned = { ...structuredClone(seed.scopes[0]), environment: "production", display_name: "Assigned production" };
  const other = { ...assigned, safe_ref: "environment:other-production", display_name: "Other production" };
  state.scopes = [other, { ...structuredClone(seed.scopes[1]), environment: "production", parent_ref: assigned.safe_ref }, assigned];
  state.session.scope_refs.push(other.safe_ref);
  await page.goto("/fleet");
  await expect(page).toHaveURL(/dashboard\?dashboard=fleet/);
  await page.getByRole("button", { name: "Registered deployment inventory", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Dashboards", exact: true })).toBeVisible();
  await expect(page.locator("table").getByText("system:reference", { exact: true })).toBeVisible();
  await expect(page.getByText("No verified deployments are registered in this environment.", { exact: true })).toHaveCount(0);
  await page.goto("/");
  await page.getByRole("button", { name: /^Authorized scope/ }).click();
  await expect(page.getByRole("option", { name: /Reference application.*Assigned production/ })).toBeVisible();
  await expect(page.getByRole("option", { name: /Other production — environment/ })).toBeVisible();
});

test("Cleanup previews preserve protected history, require fresh conflict review, and submit only the reviewed digest", async ({ page }) => {
  await enterpriseFixture(page);
  const firstDigest = "sha256:" + "1".repeat(64), secondDigest = "sha256:" + "2".repeat(64);
  let preview = { preview_digest: firstDigest, keep_per_column: 2, archived_refs: [] as string[], items: [
    { ref: "candidate:unused", kind: "candidate", state: "certified", disposition: "archive", reasons: [] },
    { ref: "candidate:protected", kind: "candidate", state: "certified", disposition: "protected", reasons: ["referenced-by-nominations"] },
    { ref: "review:retained", kind: "deployment-review", state: "verified", disposition: "keep", reasons: [] },
  ] };
  let failure: "read" | "conflict" | "write" | undefined;
  let reads = 0;
  let releaseApply!: () => void, observeApply!: () => void;
  const applyGate = new Promise<void>(resolve => { releaseApply = resolve; });
  const applySent = new Promise<void>(resolve => { observeApply = resolve; });
  const writes: any[] = [];
  await page.route("**/v1/enterprise/retention", async route => {
    if (route.request().method() === "GET") {
      reads++;
      if (failure === "read") return route.fulfill({ status: 503, json: { detail: "Cleanup preview unavailable." } });
      return route.fulfill({ json: preview });
    }
    const body = route.request().postDataJSON(); writes.push(body);
    if (failure === "conflict") return route.fulfill({ status: 409, json: { detail: "Retention dependencies changed. Review the new preview." } });
    if (failure === "write") return route.fulfill({ status: 503, json: { detail: "Cleanup could not be confirmed." } });
    expect(body).toEqual({ preview_digest: preview.preview_digest });
    observeApply(); await applyGate;
    preview = { ...preview, archived_refs: ["candidate:unused"], items: preview.items.filter(item => item.disposition !== "archive") };
    await route.fulfill({ json: preview });
  });
  await page.goto("/dashboard?dashboard=maintenance");
  expect(reads).toBe(0);
  const open = page.getByRole("button", { name: "Review unused entries", exact: true });
  await open.click();
  const panel = page.getByRole("heading", { name: "Dependency-safe cleanup", exact: true });
  await expect(panel).toBeVisible();
  for (const value of ["candidate:unused", "candidate:protected", "review:retained", "referenced-by-nominations"])
    await expect(page.getByText(value, { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Close cleanup preview", exact: true }).click();
  await expect(panel).not.toBeVisible();
  expect(writes).toHaveLength(0);
  await open.click();
  const apply = page.getByRole("button", { name: "Remove unused entries", exact: true });
  await expect(apply).toBeEnabled();
  failure = "conflict";
  await apply.click();
  await expect(page.getByText("Cleanup dependencies changed. Retry to review a fresh preview before removing entries.", { exact: true })).toBeVisible();
  await expect(apply).toBeDisabled();
  expect(writes).toEqual([{ preview_digest: firstDigest }]);
  preview = { ...preview, preview_digest: secondDigest };
  failure = "read";
  await page.getByRole("button", { name: "Retry loading", exact: true }).click();
  await expect(page.getByText("Cleanup preview unavailable.", { exact: true })).toBeVisible();
  await expect(apply).toBeDisabled();
  failure = undefined;
  await page.getByRole("button", { name: "Retry loading", exact: true }).click();
  await expect(apply).toBeEnabled();
  failure = "write";
  await apply.click();
  await expect(page.getByText("Cleanup could not be confirmed.", { exact: true })).toBeVisible();
  expect(writes[1]).toEqual({ preview_digest: secondDigest });
  failure = undefined;
  await page.getByRole("button", { name: "Retry loading", exact: true }).click();
  await expect(apply).toBeEnabled();
  await apply.click();
  await applySent;
  await expect(apply).toBeDisabled();
  await expect(page.getByRole("button", { name: "Close cleanup preview", exact: true })).toBeDisabled();
  releaseApply();
  await expect(page.getByText("Unused entries removed. Referenced history is preserved.", { exact: true })).toBeVisible();
  await expect(page.getByText("candidate:unused", { exact: true })).toHaveCount(0);
  await expect(page.getByText("candidate:protected", { exact: true })).toBeVisible();
  await expect(apply).toBeDisabled();
  expect(writes).toEqual([{ preview_digest: firstDigest }, { preview_digest: secondDigest }, { preview_digest: secondDigest }]);
  expect(reads).toBeGreaterThanOrEqual(4);
});

test("Cleanup empty and read-error states cannot submit archive requests", async ({ page }) => {
  await enterpriseFixture(page);
  let fail = true, writes = 0;
  await page.route("**/v1/enterprise/retention", async route => {
    if (route.request().method() !== "GET") { writes++; return route.fulfill({ status: 500 }); }
    if (fail) return route.fulfill({ status: 503, json: { detail: "Cleanup preview unavailable." } });
    await route.fulfill({ json: { preview_digest: digest, keep_per_column: 2, items: [], archived_refs: [] } });
  });
  await page.goto("/dashboard?dashboard=maintenance");
  await page.getByRole("button", { name: "Review unused entries", exact: true }).click();
  await expect(page.getByText("Cleanup preview unavailable.", { exact: true })).toBeVisible();
  const apply = page.getByRole("button", { name: "Remove unused entries", exact: true });
  await expect(apply).toBeDisabled();
  fail = false;
  await page.getByRole("button", { name: "Retry loading", exact: true }).click();
  await expect(page.getByText("No entries require cleanup.", { exact: true })).toBeVisible();
  await expect(apply).toBeDisabled();
  expect(writes).toBe(0);
});

test("A cleanup response cannot repopulate its preview after the originating workspace unmounts", async ({ page }) => {
  const state = await enterpriseFixture(page);
  // Dashboards are the Execute persona's menu section (17d4a089); this user holds both personas.
  state.session.console_roles.push("operator");
  const initial = { preview_digest: digest, keep_per_column: 2, archived_refs: [], items: [
    { ref: "candidate:initial-preview", kind: "candidate", state: "certified", disposition: "archive", reasons: [] },
  ] };
  let fresh = false;
  let releasePost!: () => void, observePost!: () => void, releaseRead!: () => void, observeRead!: () => void;
  const postGate = new Promise<void>(resolve => { releasePost = resolve; });
  const postSent = new Promise<void>(resolve => { observePost = resolve; });
  const readGate = new Promise<void>(resolve => { releaseRead = resolve; });
  const readSent = new Promise<void>(resolve => { observeRead = resolve; });
  await page.route("**/v1/enterprise/retention", async route => {
    if (route.request().method() === "POST") {
      expect(route.request().postDataJSON()).toEqual({ preview_digest: digest });
      observePost(); await postGate;
      return route.fulfill({ json: { ...initial, items: [{ ...initial.items[0], ref: "candidate:old-response" }] } });
    }
    if (fresh) {
      observeRead(); await readGate;
      return route.fulfill({ json: { ...initial, items: [{ ...initial.items[0], ref: "candidate:fresh-preview" }] } });
    }
    await route.fulfill({ json: initial });
  });
  try {
    await page.goto("/dashboard?dashboard=maintenance");
    await page.getByRole("button", { name: "Review unused entries", exact: true }).click();
    await expect(page.getByText("candidate:initial-preview", { exact: true })).toBeVisible();
    const response = page.waitForResponse(result => result.request().method() === "POST"
      && new URL(result.url()).pathname === "/v1/enterprise/retention");
    await page.getByRole("button", { name: "Remove unused entries", exact: true }).click();
    await postSent;
    await (await navigation(page)).getByRole("link", { name: "Dashboards", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Choose a dashboard", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Dependency-safe cleanup", exact: true })).toHaveCount(0);
    releasePost(); await response;
    await expect(page.getByRole("button", { name: /^Use cases in these dashboards/ })).toBeEnabled();
    fresh = true;
    await (await navigation(page)).getByRole("link", { name: "Assistant", exact: true }).click();
    await (await navigation(page)).getByRole("link", { name: "Dashboards", exact: true }).click();
    await page.getByRole("button", { name: /^Maintenance/ }).click();
    await page.getByRole("button", { name: "Review unused entries", exact: true }).click();
    await readSent;
    await expect(page.getByText("candidate:old-response", { exact: true })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Remove unused entries", exact: true })).toBeDisabled();
    releaseRead();
    await expect(page.getByText("candidate:fresh-preview", { exact: true })).toBeVisible();
  } finally { releasePost(); releaseRead(); }
});

for (const destination of ["different address", "new history entry at the same address"] as const)
test(`A cleanup response cannot populate its preview after navigation starts to a ${destination}`, async ({ page }) => {
  await enterpriseFixture(page);
  const initial = { preview_digest: digest, keep_per_column: 2, archived_refs: [], items: [
    { ref: "candidate:initial-preview", kind: "candidate", state: "certified", disposition: "archive", reasons: [] },
  ] };
  let refreshing = false;
  let releasePost!: () => void, observePost!: () => void, releaseRead!: () => void, observeRead!: () => void;
  const postGate = new Promise<void>(resolve => { releasePost = resolve; });
  const postSent = new Promise<void>(resolve => { observePost = resolve; });
  const readGate = new Promise<void>(resolve => { releaseRead = resolve; });
  const readSent = new Promise<void>(resolve => { observeRead = resolve; });
  await page.route("**/v1/enterprise/retention", async route => {
    if (route.request().method() === "POST") {
      expect(route.request().postDataJSON()).toEqual({ preview_digest: digest });
      observePost(); await postGate;
      return route.fulfill({ json: { ...initial, items: [{ ...initial.items[0], ref: "candidate:old-response" }] } });
    }
    if (refreshing) {
      observeRead(); await readGate;
      return route.fulfill({ json: { ...initial, items: [{ ...initial.items[0], ref: "candidate:fresh-preview" }] } });
    }
    return route.fulfill({ json: initial });
  });
  try {
    await page.goto("/dashboard?dashboard=maintenance");
    await page.getByRole("button", { name: "Review unused entries", exact: true }).click();
    await expect(page.getByText("candidate:initial-preview", { exact: true })).toBeVisible();
    const response = page.waitForResponse(result => result.request().method() === "POST"
      && new URL(result.url()).pathname === "/v1/enterprise/retention");
    await page.getByRole("button", { name: "Remove unused entries", exact: true }).click();
    await postSent;
    // Advance browser history without notifying React, keeping the outgoing
    // workspace mounted during the same interval as a deferred route commit.
    await page.evaluate(sameAddress => {
      window.history.pushState({ ...window.history.state, key: "cleanup-next-entry" }, "",
        sameAddress ? window.location.href : "/dashboard");
    }, destination === "new history entry at the same address");
    await expect(page.getByRole("heading", { name: "Dependency-safe cleanup", exact: true })).toBeVisible();
    refreshing = true;
    releasePost(); await response;
    await readSent;
    await expect(page.getByText("candidate:old-response", { exact: true })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Remove unused entries", exact: true })).toBeDisabled();
    releaseRead();
    await expect(page.getByText("candidate:fresh-preview", { exact: true })).toBeVisible();
    await expect(page.getByText("candidate:old-response", { exact: true })).toHaveCount(0);
  } finally { releasePost(); releaseRead(); }
});

test("Capability reference cabinets preserve invalid Control and Build edits without changing route or dispatching", async ({ page }) => {
  for (const [role, route, label] of [
    ["admin", "/control", "Identity configuration"],
    ["builder", "/build", "Agents configuration"],
  ] as const) {
    await page.unrouteAll({ behavior: "wait" });
    const state = await enterpriseFixture(page, role);
    await page.goto(route + (route === "/control" ? "?view=configure" : route === "/build" ? "?stage=compose" : ""));
    if (route === "/control") await openProfileBindings(page);
    const editor = page.getByRole("textbox", { name: label, exact: true });
    await expect(editor).toHaveValue(/ref/);
    const input = "{unfinished capability cabinet edit";
    await editor.fill(input);
    await page.getByRole("link", { name: "Governed configuration", exact: true }).click();
    const cabinet = page.locator(".harness-cabinet");
    await expect(cabinet.getByRole("heading", { name: "Configuration", level: 2, exact: true })).toBeVisible();
    expect(new URL(page.url()).pathname).toBe(route);
    for (const tab of ["Adoption", "Evidence", "Ownership"]) {
      await cabinet.getByRole("tab", { name: tab, exact: true }).click();
      await expect(cabinet.getByRole("tab", { name: tab, exact: true })).toHaveAttribute("aria-selected", "true");
    }
    for (const width of [1440, 320]) {
      await page.setViewportSize({ width, height: 950 });
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth))
        .toBeLessThanOrEqual(1);
    }
    await page.getByRole("button", { name: "Close capability details cabinet", exact: true }).click();
    await expect(editor).toHaveValue(input);
    expect(state.calls.some(call => call.method !== "GET")).toBe(false);
  }
});

test("Builder has composition and nomination access without execution navigation or payloads", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  await page.goto("/build?stage=compose");
  await expect(page.getByRole("heading", { name: "Build a system", exact: true })).toBeVisible();
  const nav = await navigation(page);
  await expect(nav.getByRole("link", { name: "Build", exact: true })).toBeVisible();
  // Per-persona menu (plan WP CON-2): Control is the Platform Controller's section; the Builder reaches it read-only by route.
  await expect(nav.getByRole("link", { name: "Control", exact: true })).toHaveCount(0);
  await expect(nav.getByRole("link", { name: "Execute", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /prepare deployment|approve plan|execute plan/i })).toHaveCount(0);
  await page.goto("/control?view=configure"); await openProfileBindings(page);
  await expect(page.getByRole("button", { name: "Save universal controls", exact: true })).toBeDisabled();
  await page.getByRole("tab", { name: "Application profile", exact: true }).click();
  await expect(page.getByRole("button", { name: "Create draft", exact: true })).toBeDisabled();
  await page.goto("/execute");
  await expect(page.getByText(/not authorized|not available|permission|access restricted/i).first()).toBeVisible();
  expect(state.calls.some(call => call.path === "/v1/execute/deployment-reviews")).toBe(false);
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Admin-only read grants open legacy-hidden Build and Execute routes while writes and other scopes stay restricted", async ({ page }) => {
  test.setTimeout(60_000);
  const state = await enterpriseFixture(page, "admin");
  const other = "application:other";
  state.scopes.push({ ...structuredClone(seed.scopes[1]), safe_ref: other, display_name: "Other application" });
  state.session.scope_refs.push(other);
  state.session.actions.push("build:read", "execute:read");
  (state.session as any).action_scope_refs = Object.fromEntries(state.session.actions.map(action => [
    action, action.startsWith("execute:") || action === "fleet:read" ? [application, environment] : [application],
  ]));
  expect(state.session.console_roles).toEqual(["admin"]);
  expect(state.session.visible_sections).not.toContain("build");
  expect(state.session.visible_sections).not.toContain("execute");
  await page.goto("/build?stage=compose");
  await expect(page.getByRole("heading", { name: "Build a system", exact: true })).toBeVisible();
  let nav = await navigation(page);
  await expect(nav.getByRole("link", { name: "Control", exact: true })).toBeVisible();
  // Per-persona menu (plan WP CON-2): the read grants open the routes, but Build and Execute stay out of the Controller's menu.
  await expect(nav.getByRole("link", { name: "Build", exact: true })).toHaveCount(0);
  await expect(nav.getByRole("link", { name: "Execute", exact: true })).toHaveCount(0);
  const closeNavigation = page.getByRole("button", { name: "Close navigation", exact: true });
  if (await closeNavigation.isVisible()) await closeNavigation.click();
  await expect(page.getByRole("button", { name: "Save manifest", exact: true })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Submit to CI", exact: true })).toBeDisabled();
  await expect(page.getByRole("textbox", { name: "System manifest", exact: true })).toBeDisabled();
  await page.goto("/build?stage=setup");
  await expect(page.getByRole("button", { name: "Apply delivery setup", exact: true })).toBeDisabled();
  await page.goto("/build?stage=nominate");
  await expect(page.getByRole("button", { name: "Nominate for execution", exact: true })).toBeDisabled();
  await page.goto("/execute");
  await expect(page.getByRole("heading", { name: "Agent execution", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Prepare deployment", exact: true })).toBeDisabled();
  await expect.poll(() => state.calls.some(call => call.path === "/v1/build/systems")).toBe(true);
  await expect.poll(() => state.calls.some(call => call.path === "/v1/execute/deployment-reviews")).toBe(true);
  await page.getByRole("button", { name: /^Authorized scope/ }).click();
  await page.getByRole("option", { name: /Other application/ }).click();
  await expect(page.getByRole("heading", { name: "Access restricted", exact: true })).toBeVisible();
  const before = state.calls.length;
  nav = await navigation(page);
  for (const label of ["Control", "Build", "Execute"]) await expect(nav.getByRole("link", { name: label, exact: true })).toHaveCount(0);
  for (const route of ["/build?stage=compose", "/execute"]) {
    await page.goto(route);
    await expect(page.getByRole("heading", { name: "Access restricted", exact: true })).toBeVisible();
  }
  expect(state.calls.slice(before).some(call => call.path.startsWith("/v1/build/") || call.path.startsWith("/v1/execute/"))).toBe(false);
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Observer opens fleet but cannot reach control or build payloads through bookmarks", async ({ page }) => {
  const state = await enterpriseFixture(page, "observer");
  await page.goto("/fleet");
  await expect(page).toHaveURL(/dashboard\?dashboard=fleet/);
  await page.getByRole("button", { name: "Registered deployment inventory", exact: true }).click();
  const nav = await navigation(page);
  await expect(nav.getByRole("link", { name: "Dashboards", exact: true })).toBeVisible();
  await expect(nav.getByRole("link", { name: "Build", exact: true })).toHaveCount(0);
  await expect(nav.getByRole("link", { name: "Control", exact: true })).toHaveCount(0);
  for (const route of ["/control", "/build"]) {
    await page.goto(route);
    await expect(page.getByText(/not authorized|not available|permission|access restricted/i).first()).toBeVisible();
  }
  expect(state.calls.some(call => ["/v1/control/profiles", "/v1/build/systems"].includes(call.path))).toBe(false);
});

test("Combined roles retain their action-specific workspace boundaries", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  const other = "application:other";
  state.scopes.push({
    ...structuredClone(seed.scopes[1]), safe_ref: other, display_name: "Other application",
  });
  state.session.console_roles = ["admin", "builder"];
  state.session.visible_sections = ["overview", "control", "build", "releases"];
  state.session.actions = ["control:read", "control:draft", "governance:manage", "build:read", "build:edit", "build:nominate", "releases:read"];
  state.session.scope_refs.push(other);
  (state.session as any).action_scope_refs = {
    "control:read": [application], "control:draft": [application], "governance:manage": [application],
    "build:read": [other], "build:edit": [other], "build:nominate": [other],
    "releases:read": [application, other, environment],
  };
  state.systems[0].application_ref = other;
  state.governance.application_ref = other;
  state.candidates = [];
  await page.goto("/");
  await page.getByRole("button", { name: /^Authorized scope/ }).click();
  await page.getByRole("option", { name: /Other application/ }).click();
  await expect(page.getByRole("button", { name: /^Authorized scope Other application/ })).toBeVisible();
  const before = state.calls.length;
  await page.goto("/control?view=configure");
  await expect(page.getByRole("heading", { name: "Access restricted", exact: true })).toBeVisible();
  expect(state.calls.slice(before).some(call => call.path === "/v1/control/profiles")).toBe(false);
  const nav = await navigation(page);
  await expect(nav.getByRole("link", { name: "Control", exact: true })).toHaveCount(0);
  await expect(nav.getByRole("link", { name: "Build", exact: true })).toBeVisible();
  await page.goto("/build?stage=compose");
  await expect(page.getByRole("heading", { name: "Build a system", exact: true })).toBeVisible();
});

test("Administrator governs without execution authority and Operator executes without composition authority", async ({ page }) => {
  const state = await enterpriseFixture(page, "admin");
  await page.goto("/control?view=configure"); await openProfileBindings(page);
  await expect(page.getByRole("button", { name: "Save universal controls", exact: true })).toBeEnabled();
  let nav = await navigation(page);
  await expect(nav.getByRole("link", { name: "Control", exact: true })).toBeVisible();
  await expect(nav.getByRole("link", { name: "Execute", exact: true })).toHaveCount(0);
  await page.goto("/execute");
  await expect(page.getByRole("heading", { name: "Access restricted", exact: true })).toBeVisible();
  expect(state.calls.some(call => call.path === "/v1/execute/deployment-reviews")).toBe(false);
  state.session.console_roles = ["operator"];
  state.session.visible_sections = ["overview", "execute", "fleet", "releases"];
  state.session.actions = ["execute:read", "execute:prepare", "execute:approve", "execute:promote", "fleet:read", "releases:read", "evidence:query"];
  await page.reload();
  await expect(page.getByRole("heading", { name: "Agent execution", exact: true })).toBeVisible();
  nav = await navigation(page);
  await expect(nav.getByRole("link", { name: "Execute", exact: true })).toBeVisible();
  await expect(nav.getByRole("link", { name: "Control", exact: true })).toHaveCount(0);
  await expect(nav.getByRole("link", { name: "Build", exact: true })).toHaveCount(0);
  await page.goto("/build?stage=compose");
  await expect(page.getByRole("heading", { name: "Access restricted", exact: true })).toBeVisible();
  expect(state.calls.some(call => call.path === "/v1/build/systems")).toBe(false);
});

test("Control capability selection and editable configuration submit the same universal requirement", async ({ page }) => {
  const state = await enterpriseFixture(page);
  await page.goto("/control?view=configure"); await openProfileBindings(page);
  await page.getByRole("button", { name: /^Identity/ }).click();
  await page.getByRole("textbox", { name: "Identity profile reference", exact: true }).fill("identity:enterprise@2");
  const config = page.getByRole("textbox", { name: "Identity configuration", exact: true });
  await expect(config).toHaveValue(/identity:enterprise@2/);
  await config.fill(JSON.stringify({ identity_profile_ref: "identity:enterprise@3" }, null, 2));
  await page.getByRole("button", { name: "Save universal controls", exact: true }).click();
  await expect.poll(() => state.calls.find(call => call.method === "PUT" && call.path === "/v1/enterprise/governance")?.body.controls.identity_profile_ref).toBe("identity:enterprise@3");
});

test("Concurrent universal-control changes preserve local edits and require an explicit reload", async ({ page }) => {
  const state = await enterpriseFixture(page);
  await page.goto("/control?view=configure"); await openProfileBindings(page);
  const field = page.getByRole("textbox", { name: "Identity profile reference", exact: true });
  await field.fill("identity:local-unsaved@2");
  state.governance = {
    ...state.governance, version: 1,
    controls: { ...state.governance.controls, identity_profile_ref: "identity:other-admin@3" },
  };
  await page.getByRole("button", { name: "Save universal controls", exact: true }).click();
  await expect(page.getByText("Universal controls changed while you edited.", { exact: false })).toBeVisible();
  await expect(field).toHaveValue("identity:local-unsaved@2");
  await expect(page.getByRole("button", { name: "Save universal controls", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Reload baseline", exact: true }).click();
  await expect(field).toHaveValue("identity:other-admin@3");
  const staleWrite = state.calls.find(call => call.method === "PUT");
  // A refreshed baseline may block locally before dispatch; a dispatched write stays pinned.
  if (staleWrite) expect(staleWrite.body.expected_version).toBe(0);
  else expect(state.calls.filter(call => call.path === "/v1/enterprise/governance" && call.method === "GET").length).toBeGreaterThan(1);
  expect(state.governance.controls.identity_profile_ref).toBe("identity:other-admin@3");
});

test("Visual Build edits preserve universal bindings and nominate without deployment", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  await page.goto("/build?stage=compose");
  await page.getByRole("button", { name: "Inherited controls", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Universal controls (locked)", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Compose", exact: true }).click();
  await page.getByRole("button", { name: "Select agent agent:digest", exact: true }).click();
  await page.getByRole("textbox", { name: "Prompt bundle", exact: true }).fill("prompt:enterprise@2");
  const field = page.getByRole("textbox", { name: "System manifest", exact: true });
  await expect(field).toHaveValue(/prompt:enterprise@2/);
  const generated = JSON.parse(await field.inputValue());
  expect(generated.control_profile_ref).toBe(seed.systems[0].control_profile_ref);
  expect(generated.control_profile_digest).toBe(seed.systems[0].control_profile_digest);
  await page.getByRole("navigation", { name: "Build workflow" }).getByRole("button", { name: "Nominate", exact: true }).click();
  await page.getByRole("button", { name: "Nominate for execution", exact: true }).first().click();
  await expect.poll(() => state.nominations.length).toBe(1);
  const call = state.calls.find(item => item.path === "/v1/build/nominations" && item.method === "POST")!;
  expect(call.body.target_ref).toBe("target:reference");
  expect(call.key).toBeTruthy();
  expect(state.calls.filter(item => item.method === "POST").map(item => item.path)).not.toContain("/v1/execute/deployment-reviews");
});

test("Build nomination keeps full persisted references usable across narrow and desktop widths", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  const candidate = {
    ...state.candidates[0],
    candidate_ref: "candidate-39628f2a-fe56-4bb6-96a2-860c344a5905",
    release_id: "candidate-39628f2a-fe56-4bb6-96a2-860c344a5905",
    system_digest: "sha256:30f7f5a5273fc80f185822c0c9d892504d500b84bd5286fc9810ee4c9ea2f23a",
    control_profile_digest: "sha256:f979d8d6b030873a3710b70453db995aca8f2dc0069a32ee88216b1e7efb3bb1",
    source_revision: "a11ad23415252d73b7ef99c3238f783ed599d3b7",
    signature_ref: "signature:86ecca28-8b3f-447f-b13e-b3bfc694edd2",
  };
  state.candidates = [candidate];
  await page.setViewportSize({ width: 320, height: 950 });
  await page.goto("/build?stage=nominate");
  const selector = page.getByRole("button", { name: /^Certified candidate/ });
  const lineage = page.locator(".candidate-lineage");
  await expect(selector).toContainText(candidate.candidate_ref);
  await selector.click();
  await expect(page.getByRole("option", { name: candidate.candidate_ref, exact: true })).toBeVisible();
  await page.getByRole("option", { name: candidate.candidate_ref, exact: true }).click();
  for (const width of [320, 390, 768, 1440]) {
    await page.setViewportSize({ width, height: 950 });
    await expect(selector).toContainText(candidate.candidate_ref);
    await expect(lineage.getByText(candidate.system_digest, { exact: true })).toBeVisible();
    await expect(lineage.getByText(candidate.source_revision, { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Review bundle", exact: true }).click();
    await expect(page.getByRole("textbox", { name: "System manifest", exact: true })).toHaveValue(/system:reference/);
    await page.getByRole("button", { name: "Nominate", exact: true }).click();
    await expect.poll(() => page.evaluate(() =>
      document.documentElement.scrollWidth - document.documentElement.clientWidth
    ), { message: `Persisted candidate nomination must fit ${width}px without concealing its references` }).toBeLessThanOrEqual(1);
  }
  await page.getByRole("navigation", { name: "Build workflow" }).getByRole("button", { name: "Nominate", exact: true }).click();
  await page.getByRole("button", { name: "Nominate for execution", exact: true }).click();
  await expect(page.getByText("Nominated for execution", { exact: true })).toBeVisible();
  const nomination = state.calls.find(item => item.path === "/v1/build/nominations" && item.method === "POST");
  expect(nomination?.body).toEqual({ candidate_ref: candidate.candidate_ref, target_ref: "target:reference" });
});

test("Editing generated Build JSON cannot replace universal controls", async ({ page }) => {
  await enterpriseFixture(page, "builder");
  await page.goto("/build?stage=compose");
  const field = page.getByRole("textbox", { name: "System manifest", exact: true });
  await expect(field).toHaveValue(/control_profile_ref/);
  const document = JSON.parse(await field.inputValue());
  document.control_profile_ref = "control:untrusted@9";
  document.control_profile_digest = "sha256:" + "b".repeat(64);
  await field.fill(JSON.stringify(document, null, 2));
  await expect(page.getByRole("button", { name: "Save manifest", exact: true })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Submit to CI", exact: true })).toBeDisabled();
  await expect(field).toHaveValue(/control:untrusted@9/);
});

test("Locked capability overflow remains keyboard scrollable while governance is loading or unavailable", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  let unavailable = true;
  await page.route("**/v1/enterprise/governance?**", async route => {
    await held;
    await route.fulfill(unavailable
      ? { status: 503, json: { detail: "Governance is temporarily unavailable." } }
      : { json: state.governance });
  });
  await page.setViewportSize({ width: 320, height: 950 });
  const strip = page.getByRole("group", { name: "Inspect locked capabilities", exact: true });
  async function assertKeyboardAccess() {
    await expect(strip.getByRole("button")).toHaveCount(13);
    await expect(strip.locator("button:enabled")).toHaveCount(0);
    expect(await strip.evaluate(element => element.scrollWidth - element.clientWidth)).toBeGreaterThan(0);
    await page.getByRole("button", { name: /^Authorized scope/ }).focus();
    for (let index = 0; index < 20; index++) {
      await page.keyboard.press("Tab");
      if (await strip.evaluate(element => element === document.activeElement)) break;
    }
    await expect(strip).toBeFocused();
    expect(await strip.evaluate(element => element.matches(":focus-visible") &&
      parseFloat(getComputedStyle(element).outlineWidth) > 0)).toBe(true);
    const before = await strip.evaluate(element => element.scrollLeft);
    await page.keyboard.press("ArrowRight");
    await expect.poll(() => strip.evaluate(element => element.scrollLeft)).toBeGreaterThan(before);
    const accessibility = await new AxeBuilder({ page }).include(".locked-capability-strip").analyze();
    expect(accessibility.violations.filter(item => ["critical", "serious"].includes(item.impact ?? ""))).toEqual([]);
  }
  try {
    await page.goto("/build");
    await expect(strip.getByText("Loading", { exact: true })).toHaveCount(13);
    await assertKeyboardAccess();
    release();
    await expect(page.getByText("Governance is temporarily unavailable.", { exact: true })).toBeVisible();
    await expect(strip.getByText("Unavailable", { exact: true })).toHaveCount(13);
    await assertKeyboardAccess();
    unavailable = false;
    await page.getByRole("button", { name: "Retry loading", exact: true }).click();
    const deployment = strip.getByRole("button", { name: /^Inspect locked controls: Deployment (?:Bound|Unbound)$/ });
    await expect(deployment).toBeEnabled();
    await deployment.focus();
    await page.keyboard.press("Enter");
    const detail = page.getByRole("region", { name: "Locked Deployment binding details", exact: true });
    await expect(detail).toBeVisible();
    await expect(detail.getByRole("textbox")).toHaveCount(0);
    const accessibility = await new AxeBuilder({ page }).include(".locked-capability-strip").analyze();
    expect(accessibility.violations.filter(item => ["critical", "serious"].includes(item.impact ?? ""))).toEqual([]);
    expect(state.calls.some(call => call.method !== "GET")).toBe(false);
  } finally { release(); }
});

test("Locked capability drill-down preserves workload edits and exposes no governance editor", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  await page.goto("/build?stage=compose");
  await page.getByRole("textbox", { name: "Prompt bundle", exact: true }).fill("prompt:visual-handoff@2");
  const manifest = page.getByRole("textbox", { name: "System manifest", exact: true });
  const edited = await manifest.inputValue();
  await page.getByRole("button", { name: "Inherited controls", exact: true }).click();
  const locked = page.getByRole("button", { name: /^Inspect locked controls: Identity (?:Bound|Unbound)$/ });
  await locked.focus(); await page.keyboard.press("Enter");
  const details = page.getByRole("region", { name: "Locked Identity binding details", exact: true });
  await expect(details).toBeVisible();
  await expect(details.getByText(state.governance.controls.identity_profile_ref, { exact: true })).toBeVisible();
  await expect(details.getByRole("textbox")).toHaveCount(0);
  await expect(details.getByRole("link", { name: "Identity capability", exact: true })).toHaveAttribute("href", /view=harnesses.*harness=identity/);
  await page.getByRole("button", { name: /^Inspect locked controls: Policies (?:Bound|Unbound)$/ }).click();
  await expect(page.getByRole("region", { name: "Locked Policies binding details", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Compose", exact: true }).click();
  await expect(manifest).toHaveValue(edited);
  await page.getByRole("button", { name: "Save manifest", exact: true }).click();
  await expect.poll(() => state.systems[0].agents[0].prompt_bundle_ref).toBe("prompt:visual-handoff@2");
  expect(state.systems[0].control_profile_ref).toBe(seed.systems[0].control_profile_ref);
  expect(state.systems[0].control_profile_digest).toBe(seed.systems[0].control_profile_digest);
  expect(state.calls.some(call => call.method === "PUT" || call.path.startsWith("/v1/execute/"))).toBe(false);
});

test("Visual connection authority stays synchronized with JSON and retains invalid edits during drill-down", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  await page.goto("/build?stage=compose");
  await page.getByRole("tab", { name: "Connections", exact: true }).click();
  const flow = page.locator(".ability-editor .ability-flow");
  await expect(flow.getByText(seed.systems[0].edges[0].source_ref, { exact: true })).toBeVisible();
  await expect(flow.getByText(seed.systems[0].edges[0].target_ref, { exact: true })).toBeVisible();
  await page.getByRole("textbox", { name: "Authorization action", exact: true }).fill("payments:approve");
  const focused = page.getByRole("textbox", { name: "Connections configuration", exact: true });
  await expect(focused).toHaveValue(/payments:approve/);
  await expect(flow.getByText("payments:approve", { exact: true })).toBeVisible();
  const valid = await focused.inputValue();
  await focused.fill("{invalid");
  await page.getByRole("button", { name: "Inspect inherited controls", exact: true }).click();
  await page.getByRole("button", { name: /^Inspect locked controls: Contracts (?:Bound|Unbound)$/ }).click();
  await expect(focused).toHaveValue("{invalid");
  await expect(page.getByRole("button", { name: "Save manifest", exact: true })).toBeDisabled();
  await focused.fill(valid);
  await page.getByRole("button", { name: "Save manifest", exact: true }).click();
  await expect.poll(() => state.systems[0].edges[0].authorization_action).toBe("payments:approve");
  expect(state.systems[0].control_profile_ref).toBe(seed.systems[0].control_profile_ref);
});

test("Historical certificates cannot mark a stale or edited composition validated or certified", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  state.governance.active_control_profile_ref = "control:reference@2";
  state.candidates[0].system_digest = "sha256:" + "b".repeat(64);
  await page.goto("/build?stage=compose");
  await page.getByRole("button", { name: "Inherited controls", exact: true }).click();
  await expect(page.getByText("Control binding needs attention", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Compose", exact: true }).click();
  const workflow = page.getByRole("list", { name: "Composition workflow", exact: true });
  await expect(workflow.getByRole("listitem")).toHaveCount(4);
  await expect(workflow.locator(".complete, .current, [aria-current]")).toHaveCount(0);
  await page.getByRole("button", { name: "Nominate", exact: true }).click();
  await expect(page.getByRole("button", { name: /^Certified candidate/ })).toContainText(state.candidates[0].candidate_ref);
  await page.getByRole("button", { name: "Compose", exact: true }).click();
  await page.getByRole("textbox", { name: "Prompt bundle", exact: true }).fill("prompt:uncertified-edit@2");
  await expect(page.getByText("Save your manifest edits before binding controls, validating, or submitting to CI.", { exact: true })).toBeVisible();
  await expect(workflow.locator(".complete, .current, [aria-current]")).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: "System manifest", exact: true })).toHaveValue(/prompt:uncertified-edit@2/);
  await page.getByRole("button", { name: "Nominate", exact: true }).click();
  await expect(page.getByRole("button", { name: /^Certified candidate/ })).toContainText(state.candidates[0].candidate_ref);
  await page.getByRole("button", { name: "Compose", exact: true }).click();
  expect(state.calls.some(call => call.method === "POST" || call.method === "PUT")).toBe(false);
});

test("Initial Build topology frames readable measured nodes and preserves user zoom during edits", async ({ page }) => {
  await enterpriseFixture(page, "builder");
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 950 });
    await page.goto("/build?stage=compose");
    const canvas = page.locator(".enterprise-topology");
    const nodes = canvas.locator(".react-flow__node");
    await expect(nodes).toHaveCount(seed.systems[0].agents.length + seed.systems[0].entry_boundaries.length + 1 + new Set(seed.systems[0].agents.flatMap(agent => agent.capability_refs)).size);
    await expect(canvas.locator(".react-flow__edge")).toHaveCount(seed.systems[0].edges.length + seed.systems[0].entry_boundaries.length + seed.systems[0].agents.reduce((count, agent) => count + agent.capability_refs.length, 0));
    await expect.poll(() => canvas.evaluate(element => {
      const visible = element.getBoundingClientRect();
      return [...element.querySelectorAll<HTMLElement>(".react-flow__node")].every(node => {
        const bounds = node.getBoundingClientRect();
        return bounds.left >= visible.left + 8 && bounds.top >= visible.top + 8
          && bounds.right <= visible.right - 8 && bounds.bottom <= visible.bottom - 8
          && bounds.width >= 150;
      });
    }), { message: "Entry and agent nodes must be fully framed at a readable initial size" }).toBe(true);
    const viewport = canvas.locator(".react-flow__viewport");
    const beforeZoom = await viewport.evaluate(element => getComputedStyle(element).transform);
    await canvas.getByRole("button", { name: "Zoom In", exact: true }).click();
    await expect.poll(() => viewport.evaluate(element => getComputedStyle(element).transform)).not.toBe(beforeZoom);
    const transform = await viewport.evaluate(element => getComputedStyle(element).transform);
    await page.getByRole("textbox", { name: "Prompt bundle", exact: true }).fill(`prompt:zoom-preserved-${width}@2`);
    await expect(page.getByRole("textbox", { name: "System manifest", exact: true })).toHaveValue(new RegExp(`prompt:zoom-preserved-${width}@2`));
    await expect.poll(() => viewport.evaluate(element => getComputedStyle(element).transform)).toBe(transform);
  }
});

test("Overview limits cards to two without hiding retained source records and workspace options are unique", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  state.candidates[0].state = "failed";
  state.candidates[1].state = "pending";
  await page.goto("/");
  await page.goto("/dashboard?dashboard=activities");
  const column = page.getByRole("region", { name: "Certified candidates" }).or(page.locator('section[aria-label="Certified candidates"]'));
  await expect(column.locator(".summary-entry")).toHaveCount(2);
  await expect(column.getByText("candidate:enterprise-0", { exact: true })).toHaveCount(0);
  await expect(column.getByText("candidate:enterprise-1", { exact: true })).toHaveCount(0);
  await expect(column.getByText("candidate:enterprise-2", { exact: true })).toBeVisible();
  expect(state.candidates).toHaveLength(5);
  await page.getByRole("button", { name: /^Use cases in these dashboards/ }).click();
  await expect(page.getByRole("option", { name: /Reference application/ })).toHaveCount(1);
  await expect(page.getByRole("option", { name: /^Reference environment/ })).toHaveCount(0);
  await page.keyboard.press("Escape");
});

test("Right cabinets preserve unsaved composition and support keyboard close", async ({ page }) => {
  await enterpriseFixture(page, "builder");
  await page.goto("/build?stage=compose");
  const field = page.getByRole("textbox", { name: "System manifest", exact: true });
  await expect(field).toHaveValue(/system:reference/);
  const original = await field.inputValue();
  const draft = JSON.parse(original);
  draft.version += 1;
  const edited = JSON.stringify(draft, null, 2);
  await field.fill(edited);
  await page.getByRole("button", { name: "Architecture cabinet", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Architecture", exact: true })).toBeVisible();
  await expect(page.getByText("Provider-neutral SDK and adopter ports", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Close architecture cabinet", exact: true }).focus();
  await page.keyboard.press("Enter");
  await expect(field).toHaveValue(edited);
  const guides = page.getByRole("button", { name: "Guides cabinet", exact: true });
  if (await guides.isVisible()) await guides.click();
  else {
    await page.getByRole("button", { name: "More cabinets", exact: true }).click();
    await page.getByRole("menuitem", { name: "Guides cabinet", exact: true }).click();
  }
  await expect(page.getByRole("heading", { name: "Build and nominate", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Close guides cabinet", exact: true }).click();
  await expect(field).toHaveValue(edited);
});

test("Control and Build studios fit cabinet-reduced space without losing unsaved edits", async ({ page }) => {
  for (const plane of ["control", "build"] as const) {
    await page.unroute("**/v1/**");
    await enterpriseFixture(page, plane === "control" ? "admin" : "builder");
    await page.setViewportSize({ width: 1440, height: 950 });
    await page.goto(`/${plane}${plane === "control" ? "?view=configure" : "?stage=compose"}`);
    if (plane === "control") await openProfileBindings(page);
    const editor = page.getByRole("textbox", { name: plane === "control" ? "Identity configuration" : "System manifest", exact: true });
    await expect(editor).toHaveValue(/^\s*\{/);
    const original = JSON.parse(await editor.inputValue());
    const edited = JSON.stringify(plane === "control"
      ? { ...original, identity_profile_ref: "identity:unsaved-cabinet-edit@2" }
      : { ...original, version: original.version + 1 }, null, 2);
    await editor.fill(edited);
    expect(await page.locator(`.${plane}-studio`).evaluate(element => {
      const configuration = element.querySelector(".configuration-studio")!.getBoundingClientRect();
      const workbench = element.querySelector(".capability-workbench, .build-workbench")!.getBoundingClientRect();
      return configuration.left >= workbench.right && Math.abs(configuration.top - workbench.top) < 1;
    }), "At full desktop width the editable configuration stays beside its visual controls").toBe(true);
    await page.getByRole("button", { name: "Architecture cabinet", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Architecture", exact: true })).toBeVisible();
    for (const width of [1440, 1280]) {
      await page.setViewportSize({ width, height: 950 });
      await expectStudioFits(page, plane);
      await expect(editor).toHaveValue(edited);
    }
    await page.getByRole("button", { name: "Close architecture cabinet", exact: true }).click();
    await expect(editor).toHaveValue(edited);
  }
});

test("Release tabs distinguish platform packages from verified agent releases", async ({ page }) => {
  await enterpriseFixture(page, "observer");
  await page.goto("/releases");
  await expect(page.getByRole("heading", { name: "AIGP 0.2.1", exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Deployed agents", exact: true }).click();
  await expect(page.getByText("release:enterprise-0", { exact: true })).toBeVisible();
  await expect(page.getByText("commit:source-0", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("release:enterprise-4", { exact: true })).toHaveCount(0);
});

test("Fleet shows verified lineage while absent telemetry remains unknown", async ({ page }) => {
  await enterpriseFixture(page, "observer");
  await page.goto("/fleet");
  await expect(page).toHaveURL(/dashboard\?dashboard=fleet/);
  await page.getByRole("button", { name: "Registered deployment inventory", exact: true }).click();
  await expect(page.getByText("operator:production", { exact: true })).toBeVisible();
  await expect(page.getByText("commit:source-0", { exact: true }).first()).toBeVisible();
  await expect(page.getByText(/unknown/i).first()).toBeVisible();
  await expect(page.getByText("healthy", { exact: true })).toHaveCount(0);
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations.filter(item => ["serious", "critical"].includes(item.impact ?? ""))).toEqual([]);
  test.info().annotations.push({ type: "enterprise-a11y", description: `fleet:${results.violations.length}` });
});

test("Control opens current setup, progressively inspects all capability bindings, then configures without writing on navigation", async ({ page }) => {
  const state = await enterpriseFixture(page);
  await page.route("**/v1/control/configurations?**", route => route.fulfill({ json: {
    application_ref: application, governance_digest: state.governance.digest, configuration_digest: null,
    identity: { provider_kind: "development", groups: [], client_ids: [], directory_status: "not-configured",
      scope_claim: "aigp:scope_refs", source: "controlled-authentication-configuration" },
    entries: [{
      capability: "identity", label: "Identity", version: 0, digest: null, inherited: true, required: true,
      profile_refs: [state.governance.controls.identity_profile_ref], configuration: null, status: "binding-only",
      apply_status: "not-applied", schema_name: "BaseOidcAuthConfig", source_path: "sdk/core/src/agentic_harness/shared/identity/config.py",
      fields: [], configuration_schema: {},
    }, {
      capability: "deployment", label: "Deployment", version: 0, digest: null, inherited: true, required: false,
      profile_refs: [state.governance.controls.deployment_profile_ref], configuration: null, status: "binding-only",
      apply_status: "not-applied", schema_name: "BaseDeploymentSecurityConfig", source_path: "sdk/delivery/src/agentic_harness_delivery/deployment/config.py",
      fields: [{ name: "api_host_enable_tls", label: "API host enable TLS", type: "boolean", required: false,
        default_value: false, description: "Enable transport encryption for the API host.", enum_values: [] }],
      configuration_schema: { type: "object", properties: { api_host_enable_tls: { type: "boolean" } } },
    }],
  } }));
  await page.goto("/control");
  await expect(page.getByRole("tab", { name: "Current setup", exact: true })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("textbox", { name: "Identity configuration", exact: true })).toHaveCount(0);
  const architecture = page.getByLabel("Enterprise control architecture", { exact: true });
  await expect(architecture.getByRole("button")).toHaveCount(13);
  await architecture.getByRole("button", { name: /^Inspect Deployment .* current setup$/ }).click();
  await expect(page.getByRole("button", { name: /^Control blueprint/ })).toContainText("Deployment");
  await expect(page.getByText("Not configured", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Binding and lineage", exact: true }).click();
  await expect(page.getByText(state.governance.digest, { exact: true }).first()).toBeVisible();
  await expect(page.getByText("No configuration applied", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Configure blueprint parameters", exact: true }).click();
  await page.getByRole("tab", { name: "Configure parameters", exact: true }).click();
  await expect(page.getByRole("textbox", { name: "Deployment SDK configuration", exact: true })).toHaveValue(/"api_host_enable_tls": false/);
  await page.getByRole("button", { name: "Storage and integration (1)", exact: true }).click();
  await expect(page.getByRole("checkbox", { name: "API host enable TLS", exact: true })).not.toBeChecked();
  await openProfileBindings(page);
  await page.getByRole("navigation", { name: "Control capabilities", exact: true }).getByRole("button").filter({ has: page.getByText("Deployment", { exact: true }) }).click();
  await expect(page.getByRole("textbox", { name: "Deployment configuration", exact: true })).toHaveValue(/deployment:reviewed@1/);
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Control overflow tabs have accessible names at 320px across setup, enterprise baseline and application profile", async ({ page }) => {
  const state = await enterpriseFixture(page);
  await page.setViewportSize({ width: 320, height: 800 });
  await page.goto("/control");
  await expect(page.getByRole("tab", { name: "Current setup", exact: true })).toHaveAttribute("aria-selected", "true");
  const scan = async () => {
    const results = await new AxeBuilder({ page }).analyze();
    expect(results.violations.filter(item => ["serious", "critical"].includes(item.impact ?? ""))).toEqual([]);
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  };
  await expect(page.getByRole("button", { name: "Show previous control sections", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Show next control sections", exact: true })).toBeVisible();
  await scan();
  await page.getByRole("button", { name: "Show next control sections", exact: true }).click();
  await page.getByRole("tab", { name: "Configure controls", exact: true }).click();
  await openProfileBindings(page);
  await expect(page.getByRole("textbox", { name: "Identity configuration", exact: true })).toHaveValue(/identity:console@1/);
  await expect(page.getByRole("tab", { name: "Enterprise baseline", exact: true })).toHaveAttribute("aria-selected", "true");
  await scan();
  await page.getByRole("button", { name: "Show next control views", exact: true }).click();
  await page.getByRole("tab", { name: "Application profile", exact: true }).click();
  await expect(page.getByRole("tab", { name: "Application profile", exact: true })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("textbox", { name: "Identity configuration", exact: true })).toHaveValue(/identity:console@1/);
  await scan();
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

test("Build preserves a step selected during initial loading and clears only the prior system draft when switching systems", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  const second = { ...structuredClone(seed.systems[0]), system_ref: "system:second", version: 7 };
  state.systems.push(second);
  await page.route("**/v1/build/systems/*/setup", async route => {
    const selected = decodeURIComponent(new URL(route.request().url()).pathname.split("/")[4]);
    const view = state.setupView();
    await route.fulfill({ json: { ...view, setup: { ...view.setup, system_ref: selected } } });
  });
  let release!: () => void, started!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  const loading = new Promise<void>(resolve => { started = resolve; });
  await page.route("**/v1/build/systems", async route => {
    if (route.request().method() !== "GET") return route.fallback();
    started(); await held; await route.fallback();
  });
  try {
    await page.goto("/build");
    await loading;
    const compose = page.getByRole("navigation", { name: "Build workflow" }).getByRole("button", { name: "Compose", exact: true });
    await compose.click();
    await expect(compose).toHaveAttribute("aria-current", "step");
    release();
    const manifest = page.getByRole("textbox", { name: "System manifest", exact: true });
    await expect(manifest).toHaveValue(JSON.stringify(seed.systems[0], null, 2));
    await expect(compose).toHaveAttribute("aria-current", "step");
    await expect(page.getByRole("button", { name: "Bind active controls", exact: true })).toBeVisible();
    await manifest.fill(JSON.stringify({ ...seed.systems[0], version: 99 }, null, 2));
    await selectOption(page, "Agent system", second.system_ref);
    await expect(compose).toHaveAttribute("aria-current", "step");
    await expect(manifest).toHaveValue(JSON.stringify(second, null, 2));
    await selectOption(page, "Agent system", seed.systems[0].system_ref);
    await expect(compose).toHaveAttribute("aria-current", "step");
    await expect(manifest).toHaveValue(JSON.stringify(seed.systems[0], null, 2));
    expect(state.calls.some(call => call.method !== "GET")).toBe(false);
  } finally { release(); }
});

test("Build delivery choices generate version-fenced payloads with inherited CI and evaluations locked", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  await page.goto("/build");
  await expect(page.getByRole("heading", { name: "Universal controls (locked)", exact: true })).toBeVisible();
  await expect(page.getByRole("textbox", { name: "System manifest", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Show previous Build stages", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Use case and delivery", exact: true }).click();
  const config = page.getByRole("textbox", { name: "Delivery setup configuration", exact: true });
  await expect(config).toHaveValue(/"expected_version": 1/);
  await page.getByRole("textbox", { name: "Use case", exact: true }).fill("Invoice operations");
  await page.getByRole("textbox", { name: "Accountable owner", exact: true }).fill("owner:finance-platform");
  for (const [label, value] of [["Runtime", "runtime:python@1"], ["SDK release", "sdk:aigp@0.2.1"], ["Orchestration", "orchestration:deterministic@1"], ["Workload identity", "identity:worker@1"]]) await selectOption(page, label, value);
  await expect(page.getByRole("checkbox", { name: "gate:contracts@1", exact: true })).toBeDisabled();
  await expect(page.getByRole("checkbox", { name: "evaluation:reference@1", exact: true })).toBeDisabled();
  await page.getByRole("checkbox", { name: "gate:security@1", exact: true }).check();
  await page.getByRole("checkbox", { name: "evaluation:quality@1", exact: true }).check();
  const payload = JSON.parse(await config.inputValue());
  expect(payload.required_gate_refs).toEqual(["gate:contracts@1", "gate:security@1"]);
  expect(payload.evaluation_profile_refs).toEqual(["evaluation:reference@1", "evaluation:quality@1"]);
  await page.getByRole("button", { name: "Apply delivery setup", exact: true }).click();
  await expect(page.getByText("Delivery setup applied.", { exact: false })).toBeVisible();
  const applied = state.calls.find(call => call.method === "PUT" && call.path.endsWith("/setup"));
  expect(applied?.body).toEqual(payload);
  expect(applied?.body.expected_version).toBe(1);
  await page.getByRole("button", { name: "CI and evaluations", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Certification requirements", exact: true })).toBeVisible();
  await expect(page.getByText("evaluation:quality@1", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Review bundle", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Configuration bundle", exact: true })).toBeVisible();
  const selectedStage = page.getByRole("navigation", { name: "Build workflow" }).getByRole("button", { name: "Review bundle", exact: true });
  await expect(selectedStage).toHaveAttribute("aria-current", "step");
  await expect.poll(() => selectedStage.evaluate(element => {
    const stage = element.getBoundingClientRect(), navigation = element.parentElement!.getBoundingClientRect();
    return stage.left >= navigation.left - 1 && stage.right <= navigation.right + 1;
  })).toBe(true);
  await expect(page.getByRole("textbox", { name: "System manifest", exact: true })).toHaveValue(/control_profile_ref/);
  const starter = page.getByRole("textbox", { name: "Generated app.py", exact: true });
  await expect(starter).toHaveValue(/from agentic_harness.core import/);
  await starter.fill((await starter.inputValue()) + "\n# Enterprise local source edit\n");
  const downloadEvent = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download configuration bundle", exact: true }).click();
  const download = await downloadEvent;
  expect(download.suggestedFilename()).toBe("aigp-system-reference-bundle.json");
  const stream = await download.createReadStream();
  const chunks: Buffer[] = [];
  for await (const chunk of stream!) chunks.push(Buffer.from(chunk));
  const bundle = JSON.parse(Buffer.concat(chunks).toString("utf8"));
  expect(bundle.application_ref).toBe(application);
  expect(bundle.system_manifest).toEqual(seed.systems[0]);
  expect(bundle.delivery_setup.use_case).toBe("Invoice operations");
  expect(bundle.control_binding).toEqual({ profile_ref: seed.systems[0].control_profile_ref, digest: seed.systems[0].control_profile_digest });
  expect(bundle.certification_state).toBe("requires-exact-candidate-evidence");
  expect(bundle.generated_files["app.py"]).toContain("# Enterprise local source edit");
  expect(bundle.generated_files["requirements.txt"]).toContain("aigp-agentic-harness==0.2.1");
  expect(JSON.parse(bundle.generated_files["ci-requirements.json"]).evaluation_profile_refs).toEqual(payload.evaluation_profile_refs);
  expect(bundle.edited_starter_files).toEqual(["app.py"]);
  expect(bundle.starter_state).toBe("local-scaffold-not-submitted-to-ci");
  expect(bundle.runtime_wiring_status).toBe("adopter-wiring-required");
  expect(state.calls.some(call => call.path.startsWith("/v1/execute/") && call.method !== "GET")).toBe(false);
});

test("Build setup preserves malformed input, blocks inherited gate removal and recovers an explicit concurrent-update conflict", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  let rejectUpdate = true;
  await page.route("**/v1/build/systems/*/setup", async route => {
    if (route.request().method() !== "PUT" || !rejectUpdate) return route.fallback();
    await route.fulfill({ status: 409, json: { detail: "Delivery setup changed. Reload before applying." } });
  });
  await page.goto("/build?stage=setup");
  const config = page.getByRole("textbox", { name: "Delivery setup configuration", exact: true });
  await expect(config).toHaveValue(/"expected_version": 1/);
  const original = await config.inputValue();
  for (const invalid of ["", "{", "null", JSON.stringify({ ...JSON.parse(original), required_gate_refs: [] }), JSON.stringify({ ...JSON.parse(original), control_profile_ref: "control:untrusted@9" })]) {
    await config.fill(invalid); await expect(config).toHaveValue(invalid);
    await expect(page.getByRole("button", { name: "Apply delivery setup", exact: true })).toBeDisabled();
  }
  await config.fill(original);
  await page.getByRole("textbox", { name: "Use case", exact: true }).fill("Preserved unsaved case");
  const edited = await config.inputValue();
  await page.getByRole("button", { name: "Apply delivery setup", exact: true }).click();
  await expect(page.getByText("Delivery setup changed. Reload before applying.", { exact: true })).toBeVisible();
  await expect(config).toHaveValue(edited);
  await page.getByRole("button", { name: "Reload setup", exact: true }).click();
  await expect(config).toHaveValue(original);
  rejectUpdate = false;
  expect(state.calls.filter(call => call.method === "PUT")).toHaveLength(0);
});

test("Build helper binds the selected system and refuses stale setup proposals before any apply", async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  const second = { ...structuredClone(seed.systems[0]), system_ref: "system:second" };
  state.systems.push(second);
  const requests: any[] = [];
  let stale = true;
  await page.route("**/v1/build/systems/*/setup", async route => {
    const selected = decodeURIComponent(new URL(route.request().url()).pathname.split("/")[4]);
    const view = state.setupView();
    await route.fulfill({ json: { ...view, selected_system_digest: digest,
      setup: { ...view.setup, system_ref: selected } } });
  });
  await page.route("**/v1/assistant/proposals", async route => {
    const body = route.request().postDataJSON(); requests.push(body);
    await route.fulfill({ json: {
      proposal_ref: `proposal:build-${requests.length}`, section: "build", application_ref: application,
      source: "guided", model_ref: null, summary: stale ? "Inspect the stale proposal." : "Inspect the exact selected-system proposal.",
      recommendations: [], proposed_configuration: { use_case: "Assistant proposed use case" }, configuration_format: "json",
      applies_automatically: false, can_apply: true, required_action: "build:edit", context_digest: digest,
      system_ref: stale ? "system:reference" : second.system_ref, system_digest: digest,
      build_setup_digest: state.setupView().setup.digest, governance_digest: state.governance.digest,
      control_mode: "application", observed_at: new Date().toISOString(), limitation: "Controlled fixture guidance.",
    } });
  });
  await page.goto("/build?stage=setup");
  await selectOption(page, "Agent system", second.system_ref);
  await expect(page.getByRole("textbox", { name: "Delivery setup configuration", exact: true })).toHaveValue(/expected_version/);
  await page.getByRole("button", { name: "AIGP assistant", exact: true }).click();
  await page.getByRole("textbox", { name: "What would you like to set up?", exact: true }).fill("Explain the second system's delivery setup.");
  await page.getByRole("button", { name: "Ask assistant", exact: true }).click();
  await expect(page.getByText("Inspect the stale proposal.", { exact: true })).toBeVisible();
  expect(requests[0]).toEqual({ section: "build", application_ref: application, environment,
    system_ref: second.system_ref, control_mode: "application", control_capability: null, message: "Explain the second system's delivery setup." });
  await page.getByRole("button", { name: "Review in Build", exact: true }).click();
  await expect(page.getByText("The selected system, delivery setup or inherited controls changed. Request a fresh Build proposal.", { exact: true })).toBeVisible();
  expect(state.calls.some(call => call.method === "PUT")).toBe(false);
  stale = false;
  await page.getByRole("textbox", { name: "What would you like to set up?", exact: true }).fill("Propose a use case for the selected second system.");
  await page.getByRole("button", { name: "Ask assistant", exact: true }).click();
  await expect(page.getByText("Inspect the exact selected-system proposal.", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Review in Build", exact: true }).last().click();
  await expect(page.getByRole("heading", { name: "Review helper proposal", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Apply proposal to local draft", exact: true }).click();
  await expect(page.getByRole("textbox", { name: "Use case", exact: true })).toHaveValue("Assistant proposed use case");
  expect(state.calls.some(call => call.method === "PUT")).toBe(false);
  expect(requests).toHaveLength(2);
});

test("Control helper sends the current enterprise mode and refuses a proposal bound to another mode", async ({ page }) => {
  const state = await enterpriseFixture(page, "admin"), requests: any[] = [];
  await page.route("**/v1/assistant/proposals", async route => {
    const body = route.request().postDataJSON(); requests.push(body);
    await route.fulfill({ json: {
      proposal_ref: "proposal:wrong-control-mode", section: "control", application_ref: application,
      source: "guided", model_ref: null, summary: "Review the mode-bound proposal.", recommendations: [],
      proposed_configuration: { identity_profile_ref: "identity:proposed@2" }, configuration_format: "json",
      applies_automatically: false, can_apply: true, required_action: "control:draft", context_digest: digest,
      system_ref: null, system_digest: null, build_setup_digest: null, governance_digest: state.governance.digest,
      control_mode: "application", observed_at: new Date().toISOString(), limitation: "Controlled fixture guidance.",
    } });
  });
  await page.goto("/control?view=configure"); await openProfileBindings(page);
  await expect(page.getByRole("textbox", { name: "Identity configuration", exact: true })).toHaveValue(/identity_profile_ref/);
  await page.getByRole("button", { name: "AIGP assistant", exact: true }).click();
  await page.getByRole("textbox", { name: "What would you like to set up?", exact: true }).fill("Inspect the enterprise identity baseline.");
  await page.getByRole("button", { name: "Ask assistant", exact: true }).click();
  await expect(page.getByText("Review the mode-bound proposal.", { exact: true })).toBeVisible();
  expect(requests).toEqual([{ section: "control", application_ref: application, environment, system_ref: null,
    control_mode: "enterprise", control_capability: null, message: "Inspect the enterprise identity baseline." }]);
  await page.getByRole("button", { name: "Review in Control", exact: true }).click();
  await expect(page.getByText("The selected Control editor or baseline changed. Request a fresh Control proposal.", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Close AIGP assistant", exact: true }).click();
  await expect(page.getByRole("textbox", { name: "Identity configuration", exact: true })).not.toHaveValue(/identity:proposed@2/);
  expect(state.calls.some(call => call.method !== "GET")).toBe(false);
});

for (const status of [200, 409]) test(`A late ${status} delivery-setup response cannot refresh or announce in an unmounted workspace`, async ({ page }) => {
  const state = await enterpriseFixture(page, "builder");
  let release!: () => void, dispatched!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; }), sent = new Promise<void>(resolve => { dispatched = resolve; });
  let reads = 0;
  await page.route("**/v1/build/systems/*/setup", async route => {
    if (route.request().method() === "GET") { reads++; return route.fallback(); }
    const body = route.request().postDataJSON();
    expect(body.expected_version).toBe(1); expect(body.use_case).toBe("Held originating setup.");
    dispatched(); await held;
    await route.fulfill({ status, json: status === 409 ? { detail: "Originating setup changed." } : state.setupView() });
  });
  try {
    await page.goto("/build?stage=setup");
    await page.getByRole("textbox", { name: "Use case", exact: true }).fill("Held originating setup.");
    const finished = page.waitForResponse(response => response.request().method() === "PUT" && response.url().endsWith("/setup"));
    await page.getByRole("button", { name: "Apply delivery setup", exact: true }).click();
    await sent;
    const initialReads = reads;
    await (await navigation(page)).getByRole("link", { name: "Assistant", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Assistant", exact: true })).toBeVisible();
    release(); await finished;
    await expect(page.getByText("Delivery setup applied.", { exact: false })).toHaveCount(0);
    await expect(page.getByText("Originating setup changed.", { exact: true })).toHaveCount(0);
    expect(reads).toBe(initialReads);
  } finally { release(); }
});
