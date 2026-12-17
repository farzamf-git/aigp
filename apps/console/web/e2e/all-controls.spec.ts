import { expect, test, type Page, type Route } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import seed from "./seed.json" with { type: "json" };

// These deterministic browser fixtures exercise states that are unsafe or
// unavailable to manufacture in a shared live environment. Hosted journeys
// separately prove real authentication, persistence, CI and infrastructure.
const application = "application:reference", environment = "environment:reference";
const digest = "sha256:" + "a".repeat(64);
function check(...ids: string[]) {
  for (const id of ids) test.info().annotations.push({ type: "ui-check", description: id });
}
async function openProfileBindings(page: Page) {
  const trigger = page.getByRole("button", { name: "Profile bindings and activation", exact: true });
  await expect(trigger).toBeVisible();
  if (await trigger.getAttribute("aria-expanded") !== "true") await trigger.click();
  await expect(trigger).toHaveAttribute("aria-expanded", "true");
}
async function nominatedWorkspace(page: Page) {
  const phase = page.getByRole("tab", { name: "Exact plan and approval", exact: true });
  await phase.click();
  // A review link with no lifecycle opens this tab, so selecting it again writes nothing.
  await expect.poll(() => new URL(page.url()).searchParams.get("lifecycle") ?? "nominated").toBe("nominated");
  await expect(phase).toHaveAttribute("aria-selected", "true");
  return page.getByRole("tabpanel", { name: "Exact plan and approval", exact: true });
}
async function inspectAuditNomination(page: Page) {
  await (await nominatedWorkspace(page)).getByRole("button", { name: "Inspect audit", exact: true }).click();
  await expect.poll(() => new URL(page.url()).searchParams.get("nomination")).toBe("nomination:audit");
  await expect(page.getByRole("button", { name: "Prepare deployment", exact: true })).toBeEnabled();
}
async function choose(page: Page, name: string, option: string) {
  const trigger = page.getByRole("button", { name: new RegExp(`^${name}`) });
  await trigger.click();
  const item = page.getByRole("option", { name: new RegExp(option) });
  await expect(item).toBeVisible();
  // Cloudscape selects on mouse-up. Wait for its opening placement animation
  // before clicking, then prove selection dismissed the native popup. When
  // reselecting the current review, unchanged URL/history alone prove nothing.
  const popup = page.locator('[data-open="true"]').filter({ has: item });
  await item.scrollIntoViewIfNeeded();
  await expect.poll(() => popup.evaluate(element => element.getAnimations({ subtree: true })
    .filter(animation => animation.pending || animation.playState === "running").length)).toBe(0);
  await item.click();
  await expect(trigger).toHaveAttribute("aria-expanded", "false");
  await expect(item).not.toBeVisible();
}
async function manifestField(page: Page, name: string) {
  if (name === "Control manifest") {
    await openProfileBindings(page);
    await page.getByRole("tab", { name: "Application profile", exact: true }).click();
    if (!await page.getByRole("textbox", { name, exact: true }).isVisible())
      await page.getByRole("button", { name: "Full manifest", exact: true }).click();
  }
  const field = page.getByRole("textbox", { name });
  await expect(field).toHaveValue(/^\s*\{/);
  return field;
}
async function fixture(page: Page, changes: Record<string, any> = {}) {
  const now = new Date().toISOString();
  const candidate = { candidate_ref: "candidate:audit", release_id: "release:audit", system_ref: "system:reference",
    system_digest: digest, control_profile_ref: "control:reference@1", control_profile_digest: digest,
    source_revision: "audit-source", signature_ref: "signature:audit", state: "certified", evidence_refs: [], created_at: now };
  const receipt = { intent: { target: { provider: "aws", scope_ref: "aws:reference", environment,
    principal_ref: "executor:audit", regions: ["us-west-2"] }, release: { ref: "release:audit", digest },
    verification: { ref: "verification:audit" }, recovery: { ref: "recovery:audit" },
    allow_removals: false, allow_replacements: false,
    requirements: [{ check_id: "identity-bound", max_age_seconds: 120, recheck_before_each_step: true }] },
    readiness: [{ check_id: "identity-bound", outcome: "passed", observed_at: now,
      target: { provider: "aws", scope_ref: "aws:reference", environment, principal_ref: "executor:audit", regions: ["us-west-2"] } }],
    previews: [{ execution_ref: "operation:audit", no_changes: false,
      effects: [{ resource_ref: "resource:audit", action: "update", replacement: false }], coverage_gaps: [] }] };
  const review = { review_ref: "review:audit", candidate_ref: candidate.candidate_ref, target_ref: "target:reference",
    application_ref: application, environment, job_ref: "job:audit", state: "ready", plan_digest: "b".repeat(64),
    expires_at: new Date(Date.now() + 300_000).toISOString(), receipt, evidence_refs: [], created_at: now, updated_at: now };
  const state: Record<string, any> = {
    scopes: structuredClone(seed.scopes), profiles: structuredClone(seed.control_profiles),
    systems: structuredClone(seed.systems), activation: structuredClone(seed.control_activations[0]),
    targets: structuredClone(seed.targets), candidates: [candidate, { ...candidate, candidate_ref: "candidate:second" }],
    reviews: [review, { ...structuredClone(review), review_ref: "review:second", state: "verified" }],
    jobs: [{ job_ref: "job:audit", kind: "ci", state: "succeeded", scope_ref: application,
      journey_ref: "journey:audit", updated_at: now, evidence_refs: ["evidence:audit"] }],
    evidence: [{ evidence_ref: "evidence:audit", category: "Audit evidence", outcome: "passed",
      producer: "audit", attributes: { result: "Verified text: <script>window.__injected=true</script> 中文 🧪" } }],
    events: [{ sequence: 1, observed_at: now, message: "Worker completed.", evidence_ref: "evidence:audit" }],
    health: [{ component_ref: "component:audit", status: "healthy", observed_at: now,
      expires_at: new Date(Date.now() + 300_000).toISOString() }],
    releases: [{ version: "0.2.1", distributions: ["aigp-agentic-harness", "aigp-agentic-harness-delivery", "aigp-agentic-harness-testing"],
      source_revision: "release-source-audit", signature_ref: "signature:release-audit", registry: "registry:audit", evidence_refs: [] }],
    governance: { application_ref: application, version: 0,
      controls: Object.fromEntries(Object.entries(seed.control_profiles[0]).filter(([key]) => !["schema_version", "profile_id", "version", "scope_ref", "parent_profile_refs"].includes(key))),
      digest, active_control_profile_ref: "control:reference@1", active_control_profile_digest: digest,
      updated_at: now, updated_by_ref: "actor:administrator", enforcement: "binding-and-deployment-gates" },
    fleet: [], nominations: [
      { nomination_ref: "nomination:audit", candidate_ref: "candidate:audit", target_ref: "target:reference",
        application_ref: application, environment, nominated_by_ref: "actor:builder", nominated_at: now, governance_digest: digest, state: "nominated" },
      { nomination_ref: "nomination:second", candidate_ref: "candidate:second", target_ref: "target:reference",
        application_ref: application, environment, nominated_by_ref: "actor:builder", nominated_at: now, governance_digest: digest, state: "nominated" },
    ],
    session: { subject: "audit", actions: ["*"], scope_refs: ["*"] }, calls: [], ...changes,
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
    const req = route.request(), url = new URL(req.url()), path = url.pathname, method = req.method();
    const body = req.postData() ? req.postDataJSON() : null;
    state.calls.push({ method, path, body, idempotencyKey: req.headers()["idempotency-key"] });
    if (state.fail?.path === path && (state.fail.method ?? "GET") === method) {
      if (state.fail.network) return route.abort("failed");
      return route.fulfill({ status: state.fail.status, json: { detail: state.fail.detail } });
    }
    if (state.delay && method === "POST") await new Promise(resolve => setTimeout(resolve, state.delay));
    let result: any = null;
    if (path === "/v1/scopes") result = state.scopes;
    else if (path === "/v1/session") result = state.session;
    else if (path.startsWith("/v1/build/systems/") && path.endsWith("/setup")) {
      if (method === "PUT") {
        if (body.expected_version !== setupView.setup.version) return route.fulfill({ status: 409, json: { detail: "Delivery setup changed. Reload before applying." } });
        const { expected_version: _expected, ...values } = body;
        setupView = { ...setupView, setup: { ...setupView.setup, ...values, version: setupView.setup.version + 1 } };
      }
      result = setupView;
    }
    else if (path === "/v1/enterprise/governance") result = state.governance;
    else if (path === "/v1/control/configurations") result = { application_ref: application, entries: [],
      governance_digest: digest, configuration_digest: null, identity: { provider_kind: "development", groups: [], client_ids: [], directory_status: "not-configured" } };
    else if (path === "/v1/execute/fleet" || path === "/v1/releases/agents") result = state.fleet;
    else if (path === "/v1/build/nominations" || path === "/v1/execute/nominations") result = state.nominations;
    else if (path === "/v1/enterprise/retention") result = { preview_digest: digest, keep_per_column: 2, items: [], archived_refs: [] };
    else if (path === "/v1/control/profiles") result = state.profiles;
    else if (path === "/v1/control/activation") result = state.activation;
    else if (path === "/v1/control/drafts" && method === "POST") {
      state.draft = { draft_ref: "draft:audit", revision: 1, manifest: body, effective_digest: digest, state: "draft" };
      result = state.draft;
    } else if (path.endsWith("/effective")) result = state.draft;
    else if (path.endsWith("/simulate")) result = { draft_ref: "draft:audit", effective_digest: digest,
      outcome: state.simulationOutcome ?? "passed",
      findings: [{ capability: "ci", outcome: state.simulationOutcome ?? "passed",
        reason_code: state.simulationOutcome === "failed" ? "REQUIRED_PROFILE_MISSING" : "BOUND" }] };
    else if (path.endsWith("/activate")) {
      state.profiles.push(state.draft.manifest); result = state.activation;
    } else if (path === "/v1/build/systems") {
      if (method === "POST") { state.systems = [body]; result = body; }
      else result = state.systems;
    } else if (path.endsWith("/bind-control")) result = state.systems[0];
    else if (path.endsWith("/validate")) result = state.validation ?? { valid: true, findings: [] };
    else if (path.endsWith("/ci-runs")) result = { job: state.jobs[0], candidate: null };
    else if (path === "/v1/execute/candidates" || path === "/v1/build/candidates") result = state.candidates;
    else if (path === "/v1/execute/targets" || path === "/v1/build/targets") result = state.targets;
    else if (path === "/v1/execute/deployment-reviews") {
      if (method === "POST") {
        result = { ...structuredClone(review), review_ref: "review:prepared", candidate_ref: body.candidate_ref, target_ref: body.target_ref };
        state.reviews = [...state.reviews.filter((item: any) => item.review_ref !== result.review_ref), result];
      } else result = state.reviews;
    } else if (path.endsWith("/approval") || path.endsWith("/execute")) {
      const ref = decodeURIComponent(path.split("/")[4]);
      const selected = state.reviews.find((item: any) => item.review_ref === ref);
      if (!selected || selected.plan_digest !== body.expected_plan_digest) return route.fulfill({ status: 409, json: { detail: "Plan changed. Prepare a new review." } });
      selected.state = path.endsWith("/approval") ? "approved" : "verified"; result = selected;
    } else if (path === "/v1/jobs") result = state.jobs;
    else if (/^\/v1\/jobs\/[^/]+$/.test(path)) result = state.jobs.find((item: any) => item.job_ref === decodeURIComponent(path.split("/")[3]));
    else if (path.endsWith("/events")) result = state.events;
    else if (path === "/v1/execute/evidence") result = state.evidence;
    else if (path === "/v1/execute/health") result = state.health;
    else if (path === "/v1/releases") result = state.releases;
    else return route.fulfill({ status: 404, json: { detail: "Audit fixture endpoint not found" } });
    return route.fulfill({ json: result });
  });
  return state;
}

test("shell navigation, links, breadcrumbs, scope selection, persistence and recovery", async ({ page }) => {
  test.setTimeout(60_000);
  await fixture(page); await page.goto("/");
  await expect(page.getByRole("heading", { name: "Assistant", exact: true })).toBeVisible();
  if (test.info().project.name === "narrow") {
    await page.getByRole("button", { name: "Open navigation", exact: true }).click();
    await expect(page.getByRole("navigation", { name: "Console navigation" })).toBeVisible();
    check("shell-13");
  }
  for (const [label, heading] of [["Control", "Control profiles"], ["Build", "Build a system"], ["Execute", "Agent execution"], ["Releases", "Releases"], ["Assistant", "Assistant"]]) {
    const nav = page.getByRole("navigation", { name: "Console navigation" }).filter({ has: page.getByRole("link", { name: "Assistant", exact: true }) });
    if (!await nav.isVisible()) await page.getByRole("button", { name: "Open navigation", exact: true }).click();
    await nav.getByRole("link", { name: label, exact: true }).click();
    await expect(page.getByRole("heading", { name: heading, exact: true })).toBeVisible();
  }
  await choose(page, "Authorized scope", "Reference application");
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem("aigp.console.scope"))).toBe(application);
  await page.reload(); await expect(page.getByRole("button", { name: /Authorized scope Reference application/ })).toBeVisible();
  await page.goto("/build?stage=compose"); await page.getByRole("navigation", { name: "Breadcrumbs" }).getByRole("link", { name: "AIGP" }).click();
  await expect(page.getByRole("heading", { name: "Assistant", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "AIGP", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Assistant", exact: true })).toBeVisible();
  const navHome = page.getByRole("navigation", { name: "Console navigation" }).filter({ has: page.getByRole("link", { name: "Assistant", exact: true }) });
  if (!await navHome.isVisible()) await page.getByRole("button", { name: "Open navigation", exact: true }).click();
  await navHome.getByRole("link", { name: "Assistant", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Assistant", exact: true })).toBeVisible();
  await page.goto("/not-a-page");
  await page.getByRole("link", { name: "Open the overview" }).click();
  await expect(page.getByRole("heading", { name: "Assistant", exact: true })).toBeVisible();
  check("shell-01", "shell-02", "shell-03", "shell-04", "shell-05", "shell-06", "shell-07", "shell-08", "shell-11", "shell-12", "shell-15");
});

test("an unconfirmed preparation retains its payload and key across reload; a new preparation gets a new key", async ({ page }) => {
  const path = "/v1/execute/deployment-reviews";
  const state = await fixture(page, { fail: { path, method: "POST", status: 503, detail: "Dispatch could not be confirmed. Retry with the same idempotency key." } });
  await page.goto("/execute");
  await expect(page.getByRole("button", { name: "Prepare deployment", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Inspect audit", exact: true }).click();
  await page.getByRole("button", { name: "Prepare deployment", exact: true }).click();
  await expect(page.getByText("Dispatch could not be confirmed.", { exact: false })).toBeVisible();
  const first = state.calls.find((item: any) => item.path === path && item.method === "POST");
  expect(first.idempotencyKey).toBeTruthy();
  state.fail = undefined;
  await page.reload();
  await page.getByRole("button", { name: "Prepare deployment", exact: true }).click();
  await expect(page).toHaveURL(/review=review%3Aprepared/);
  // The URL updates before BrowserRouter's React transition commits. Finish
  // the replay and its locked controls before returning to the plan tab; clicking
  // the still-selected old tab would otherwise be a no-op.
  await expect(page.getByRole("tab", { name: "Exact plan and approval", exact: true })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("button", { name: "Deployment review review:prepared", exact: true })).toBeEnabled();
  await expect(page.getByText("Preparing the exact plan and readiness evidence…", { exact: true })).not.toBeVisible();
  const second = state.calls.filter((item: any) => item.path === path && item.method === "POST")[1];
  expect(second.body).toEqual(first.body);
  expect(second.idempotencyKey).toBe(first.idempotencyKey);
  await inspectAuditNomination(page);
  await page.getByRole("button", { name: "Prepare deployment", exact: true }).click();
  await expect.poll(() => state.calls.filter((item: any) => item.path === path && item.method === "POST").length).toBe(3);
  expect(state.calls.filter((item: any) => item.path === path && item.method === "POST")[2].idempotencyKey).not.toBe(first.idempotencyKey);
});

test("CI network retry retains the original key and a saved composition change gets a new one", async ({ page }) => {
  const path = "/v1/build/systems/system%3Areference/ci-runs";
  const state = await fixture(page, { fail: { path, method: "POST", network: true } });
  await page.goto("/build?stage=compose");
  await page.getByRole("button", { name: "Submit to CI", exact: true }).click();
  await expect(page.getByText("Failed to fetch", { exact: true })).toBeVisible();
  const first = state.calls.find((item: any) => item.path === path && item.method === "POST");
  expect(first.idempotencyKey).toBeTruthy();
  state.fail = undefined;
  await page.reload();
  await page.getByRole("button", { name: "Submit to CI", exact: true }).click();
  await expect(page.getByRole("heading", { name: "CI run", exact: true })).toBeVisible();
  const second = state.calls.filter((item: any) => item.path === path && item.method === "POST")[1];
  expect(second.idempotencyKey).toBe(first.idempotencyKey);
  const field = await manifestField(page, "System manifest");
  const manifest = JSON.parse(await field.inputValue());
  manifest.version += 1;
  await field.fill(JSON.stringify(manifest));
  await page.getByRole("button", { name: "Save manifest", exact: true }).click();
  await expect(page.getByText("System manifest saved.", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Submit to CI", exact: true }).click();
  await expect.poll(() => state.calls.filter((item: any) => item.path === path && item.method === "POST").length).toBe(3);
  expect(state.calls.filter((item: any) => item.path === path && item.method === "POST")[2].idempotencyKey).not.toBe(first.idempotencyKey);
});

// Keep independent Overview journeys separate so full-page navigation costs
// cannot consume another journey's deadline. Assertion deadlines and retries
// remain unchanged.
test("overview leaves details unloaded and opens the exact pending review", async ({ page }) => {
  const state = await fixture(page);
  await test.step("Overview leaves timeline and evidence unloaded", async () => {
    await page.goto("/");
    await expect(page.getByRole("button", { name: "View timeline", exact: true })).toHaveCount(0);
    await page.goto("/dashboard?dashboard=activities");
    await expect(page.getByRole("button", { name: "View timeline" })).toBeVisible();
    expect(state.calls.filter((item: any) => item.path.endsWith("/events") || item.path === "/v1/execute/evidence")).toHaveLength(0);
  });
  await test.step("Pending review opens the exact selected review", async () => {
    await page.getByRole("link", { name: /review:audit/ }).click();
    await expect(page).toHaveURL(/review=review%3Aaudit/);
  });
  check("overview-04");
});

for (const [name, id] of [["Control", "overview-01"], ["Build", "overview-02"], ["Execute", "overview-03"]]) {
  test(`overview ${name} shortcut opens its workspace and returns to Welcome`, async ({ page }) => {
    await fixture(page);
    await page.goto("/");
    await page.locator(".welcome-destinations").getByRole("link", { name: new RegExp(name) }).click();
    await expect(page).toHaveURL(new RegExp(name.toLowerCase()));
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "Assistant", exact: true })).toBeVisible();
    await expect(page.locator(".welcome-destinations").getByRole("link", { name: new RegExp(name) })).toBeVisible();
    check(id);
  });
}

test("overview timeline and evidence load on demand and display literal output", async ({ page }) => {
  const state = await fixture(page);
  await test.step("Timeline and verification evidence load on demand", async () => {
    await page.goto("/"); await page.goto("/dashboard?dashboard=activities");
    await expect(page.getByRole("button", { name: "View timeline" })).toBeVisible();
    expect(state.calls.filter((item: any) => item.path.endsWith("/events") || item.path === "/v1/execute/evidence")).toHaveLength(0);
    await page.getByRole("button", { name: "View timeline" }).click();
    await expect(page.getByText("Worker completed.", { exact: false })).toBeVisible();
    await page.getByRole("button", { name: "Verification evidence" }).click();
    await expect(page.getByText("Audit evidence", { exact: true })).toBeVisible();
  });
  await test.step("Evidence displays script-like text literally without executing it", async () => {
    await expect(page.locator("pre")).toContainText("<script>window.__injected=true</script>");
    expect(await page.evaluate(() => (window as any).__injected)).toBeUndefined();
  });
  check("overview-05", "overview-06", "cross-cutting-09");
});

test("details stay with their job, load on demand, refresh final events, and stop completed polling", async ({ page }) => {
  await page.clock.install();
  const state = await fixture(page);
  state.jobs[0].state = "running";
  await page.goto("/");
  await page.goto("/dashboard?dashboard=activities");
  await page.getByRole("button", { name: "View timeline" }).click();
  await expect(page.getByText("Worker completed.", { exact: false })).toBeVisible();
  expect(state.calls.filter((item: any) => item.path === "/v1/execute/evidence")).toHaveLength(0);
  await page.getByRole("button", { name: "Verification evidence" }).click();
  await expect(page.getByText("Audit evidence", { exact: true })).toBeVisible();
  state.jobs[0].state = "succeeded";
  state.events[0].message = "Final event persisted.";
  await page.clock.fastForward(3000);
  await expect(page.locator(".event-timeline")).toContainText("Final event persisted.");
  const detailCalls = () => state.calls.filter((item: any) => item.path.startsWith("/v1/jobs/") || item.path === "/v1/execute/evidence").length;
  const completed = detailCalls();
  await page.clock.fastForward(9000);
  expect(detailCalls()).toBe(completed);
  state.jobs.unshift({ ...state.jobs[0], job_ref: "job:later", kind: "later-job", journey_ref: "journey:later" });
  await page.clock.fastForward(3000);
  await expect(page.getByRole("table").getByText("later-job", { exact: true })).toBeVisible();
  const originalRow = page.getByRole("row").filter({ has: page.getByText("ci", { exact: true }) });
  await expect(originalRow.locator(".event-timeline")).toContainText("Final event persisted.");
  expect(detailCalls()).toBe(completed);
  await originalRow.getByRole("button", { name: "View timeline" }).click();
  await expect(page.locator(".event-timeline")).toHaveCount(0);
  await page.clock.fastForward(6000);
  expect(detailCalls()).toBe(completed);
  check("overview-05", "overview-06");
});

for (const [plane, field, action, prefix] of [["control", "Control manifest", "Create draft", "control"], ["build", "System manifest", "Save manifest", "build"]]) {
  test(`${plane} editor preserves empty and malformed inputs and enforces ownership`, async ({ page }) => {
    await fixture(page); await page.goto(`/${plane}${plane === "control" ? "?view=configure" : plane === "build" ? "?stage=compose" : ""}`);
    const input = await manifestField(page, field);
    const original = await input.inputValue();
    for (const invalid of ["", " ", "{", "null", "[]", "42"]) {
      await input.fill(invalid); await expect(input).toHaveValue(invalid);
      await expect(page.getByRole("button", { name: action, exact: true })).toBeDisabled();
      await expect(page.getByText(/manifest cannot be empty|Invalid JSON|rather than a list/).first()).toBeVisible();
    }
    const wrong = JSON.parse(original); wrong[plane === "control" ? "scope_ref" : "application_ref"] = "application:other";
    await input.fill(JSON.stringify(wrong)); await expect(page.getByRole("button", { name: action, exact: true })).toBeDisabled();
    if (plane === "control") { wrong.scope_ref = application; wrong.profile_id = "control:other"; await input.fill(JSON.stringify(wrong)); await expect(page.getByRole("button", { name: action, exact: true })).toBeDisabled(); }
    if (plane === "build") { wrong.application_ref = application; wrong.system_ref = "system:other"; await input.fill(JSON.stringify(wrong)); await expect(page.getByRole("button", { name: action, exact: true })).toBeDisabled(); }
    await input.fill(original); await expect(page.getByRole("button", { name: action, exact: true })).toBeEnabled();
    check(`${prefix}-01`, `${prefix}-02`, `${prefix}-03`, `${prefix}-05`, ...(plane === "control" ? ["control-04", "control-06"] : []));
  });
}

test("control lifecycle findings, invalidation on edit and activation", async ({ page }) => {
  const state = await fixture(page, { simulationOutcome: "failed" }); await page.goto("/control?view=configure"); await openProfileBindings(page);
  const input = await manifestField(page, "Control manifest"), original = await input.inputValue();
  await page.getByRole("button", { name: "Create draft", exact: true }).click();
  await page.getByRole("button", { name: "Resolve effective", exact: true }).click();
  await expect(page.getByText("Effective profile resolved.", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Run simulation", exact: true }).click();
  await expect(page.getByText("REQUIRED_PROFILE_MISSING", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Activate", exact: true })).toBeDisabled();
  const edited = JSON.parse(original); edited.version += 1;
  await input.fill(JSON.stringify(edited));
  state.simulationOutcome = "passed";
  await expect(page.getByRole("button", { name: "Run simulation", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Create draft", exact: true }).click();
  await page.getByRole("button", { name: "Run simulation", exact: true }).click();
  await expect(page.getByRole("button", { name: "Activate", exact: true })).toBeEnabled();
  await input.fill(original.replace('"enforce"', '"observe"'));
  await expect(page.getByRole("button", { name: "Activate", exact: true })).toBeDisabled();
  await input.fill(original); await page.getByRole("button", { name: "Create draft", exact: true }).click();
  await page.getByRole("button", { name: "Run simulation", exact: true }).click();
  await page.getByRole("button", { name: "Activate", exact: true }).click();
  await expect(page.getByText("Control profile activated.", { exact: false })).toBeVisible();
  check("control-07", "control-08", "control-09", "control-10", "control-11", "control-12");
});

test("build saving, dirty guard, bind, validation outcomes, CI and graph controls", async ({ page }) => {
  const state = await fixture(page); await page.goto("/build?stage=compose");
  const input = await manifestField(page, "System manifest");
  const changed = JSON.parse(await input.inputValue()); changed.version += 1;
  await input.fill(JSON.stringify(changed));
  for (const name of ["Bind active controls", "Validate system", "Submit to CI"]) await expect(page.getByRole("button", { name, exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Save manifest", exact: true }).click();
  await expect(page.getByText("System manifest saved.", { exact: true })).toBeVisible();
  expect(state.systems[0].version).toBe(changed.version);
  await page.getByRole("button", { name: "Bind active controls", exact: true }).click();
  await expect(page.getByText("System bound to the active Control profile.", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Validate system", exact: true }).click();
  await expect(page.getByText("System validation passed.", { exact: false })).toBeVisible();
  state.validation = { valid: false, findings: [{ code: "CONTROL_BINDING_STALE", message: "System is not bound to the active Control profile digest" }] };
  await page.getByRole("button", { name: "Validate system", exact: true }).click();
  await expect(page.getByText("System validation failed.", { exact: false })).toBeVisible();
  await expect(page.locator(".react-flow__node")).toHaveCount(changed.agents.length + changed.entry_boundaries.length + 1 + new Set(changed.agents.flatMap((agent: any) => agent.capability_refs)).size);
  await expect(page.locator(".react-flow__edge")).toHaveCount(changed.edges.length + changed.entry_boundaries.length + changed.agents.reduce((count: number, agent: any) => count + agent.capability_refs.length, 0));
  const viewport = page.locator(".react-flow__viewport");
  await page.getByRole("button", { name: "Zoom Out" }).click();
  await expect(page.getByRole("button", { name: "Zoom In" })).toBeEnabled();
  const before = await viewport.getAttribute("style");
  await page.getByRole("button", { name: "Zoom In" }).click();
  await expect.poll(() => viewport.getAttribute("style")).not.toBe(before);
  await page.getByRole("button", { name: "Zoom Out" }).click();
  await page.getByRole("button", { name: "Fit View" }).click();
  await expect(page.locator(".react-flow__controls-interactive")).toHaveCount(0);
  const pane = page.locator(".react-flow__pane");
  await pane.scrollIntoViewIfNeeded();
  const blank = await pane.evaluate(element => {
    const bounds = element.getBoundingClientRect();
    for (const fractionY of [.95, .05, .5]) for (const fractionX of [.95, .05, .5]) {
      const x = bounds.left + bounds.width * fractionX, y = bounds.top + bounds.height * fractionY;
      if (document.elementFromPoint(x, y) === element) return { x, y };
    }
    throw new Error("Topology has no visible canvas space for panning");
  });
  const panned = await viewport.getAttribute("style");
  await page.mouse.move(blank.x, blank.y); await page.mouse.down();
  await page.mouse.move(blank.x - 50, blank.y - 35, { steps: 6 }); await page.mouse.up();
  await expect.poll(() => viewport.getAttribute("style")).not.toBe(panned);
  await page.getByRole("button", { name: "Submit to CI", exact: true }).click();
  await expect(page.getByRole("heading", { name: "CI run", exact: true })).toBeVisible();
  await expect(page.getByText("Worker completed.", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Verification evidence" }).click();
  await expect(page.getByText("Audit evidence", { exact: true })).toBeVisible();
  check(...Array.from({ length: 14 }, (_, i) => `build-${String(i + 6).padStart(2, "0")}`));
});

test("execute selectors, exact URL history, approval, execution and receipt outputs", async ({ page }) => {
  // This journey spans preparation, execution and several full page loads.
  // Individual assertions retain their normal deadline.
  test.setTimeout(60_000);
  const state = await fixture(page);
  let preparedHistoryLength = 0;
  await test.step("Prepare the selected candidate and inspect the exact plan", async () => {
    await page.goto("/execute?review=review%3Aaudit&retain=source-bound#tracking");
    await nominatedWorkspace(page);
    await choose(page, "Certified candidate", "candidate:second");
    await expect(page.getByRole("button", { name: "Approve exact plan" })).toHaveCount(0);
    await choose(page, "Deployment target", "AIGP reference stack");
    await page.getByRole("button", { name: "Prepare deployment", exact: true }).click();
    await expect(page).toHaveURL(/review=review%3Aprepared/);
    expect(state.calls.find((item: any) => item.method === "POST" && item.path === "/v1/execute/deployment-reviews").body).toEqual({ candidate_ref: "candidate:second", target_ref: "target:reference" });
    for (const output of ["Candidate", "Target", "Exact plan", "Executor", "Valid until", "Change policy"]) await expect(page.getByText(output, { exact: true }).first()).toBeVisible();
  });
  await test.step("Inspect deployment contracts and the prepared operation", async () => {
    await page.getByRole("button", { name: "Deployment setup and contracts", exact: true }).click();
    const setup = page.locator("pre").filter({ hasText: '"allow_removals"' });
    for (const value of ["release:audit", digest, "aws:reference", environment, "verification:audit", "recovery:audit"])
      await expect(setup).toContainText(value);
    await expect(page.getByText("Removals blocked; replacements blocked", { exact: false })).toBeVisible();
    await page.getByRole("button", { name: "Readiness checks", exact: true }).click();
    await expect(page.getByText("identity-bound", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Provider effects", exact: true }).click();
    await expect(page.getByText("resource:audit", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Prepared operation" }).click();
    await expect(page.getByText("operation:audit", { exact: true })).toBeVisible();
    preparedHistoryLength = await page.evaluate(() => history.length);
  });
  await test.step("Approve and execute without adding history entries", async () => {
    await choose(page, "Deployment review", "review:prepared");
    await expect(page).toHaveURL(/review=review%3Aprepared/);
    await expect(page).toHaveURL(/retain=source-bound/);
    await expect(page).toHaveURL(/#tracking$/);
    await expect(page.getByRole("button", { name: "Deployment review review:prepared", exact: true })).toBeVisible();
    expect(await page.evaluate(() => history.length)).toBe(preparedHistoryLength);
    await page.getByRole("button", { name: "Approve exact plan", exact: true }).click();
    await expect(page.getByText("Exact plan approved.", { exact: false })).toBeVisible();
    expect(await page.evaluate(() => history.length)).toBe(preparedHistoryLength);
    // Execution is on the Hook-up flow tab; the tab change is the one history entry.
    await page.getByRole("tab", { name: "Hook-up flow", exact: true }).click();
    preparedHistoryLength += 1;
    await expect(page.getByRole("button", { name: "Execute approved plan", exact: true })).toBeEnabled();
    expect(await page.evaluate(() => history.length)).toBe(preparedHistoryLength);
    await page.getByRole("button", { name: "Execute approved plan", exact: true }).click();
    await expect(page.getByRole("button", { name: "Execute approved plan", exact: true })).toBeDisabled();
    await expect(page.getByRole("button", { name: /^Deployment review / })).toBeEnabled();
    expect(await page.evaluate(() => history.length)).toBe(preparedHistoryLength);
  });
  await test.step("Restore review selection through reload and browser history", async () => {
    await choose(page, "Deployment review", "review:audit");
    await expect(page).toHaveURL(/review=review%3Aaudit/);
    await expect(page.getByRole("button", { name: "Deployment review review:audit", exact: true })).toBeVisible();
    expect(await page.evaluate(() => history.length)).toBe(preparedHistoryLength + 1);
    await choose(page, "Deployment review", "review:audit");
    expect(await page.evaluate(() => history.length)).toBe(preparedHistoryLength + 1);
    await page.reload(); await expect(page.getByRole("button", { name: "Deployment review review:audit" })).toBeVisible();
    await page.goBack(); await expect(page).toHaveURL(/review=review%3Aprepared/);
    await expect(page.getByRole("button", { name: "Deployment review review:prepared", exact: true })).toBeVisible();
  });
  await test.step("Reject a missing review and hide approval", async () => {
    await page.goto("/execute?review=missing");
    await expect(page.getByText("This deployment review is not available", { exact: false })).toBeVisible();
    await expect(page.getByRole("button", { name: "Approve exact plan" })).toHaveCount(0);
  });
  check("execute-01", "execute-02", "execute-03", "execute-04", "execute-06", "execute-07", "execute-08", "execute-09", "execute-10", "execute-14", "execute-15", "execute-17");
});

test("expiry ages out without a changed server response and expired plans leave pending overview", async ({ page }) => {
  await page.clock.install();
  const state = await fixture(page);
  state.reviews[0].expires_at = new Date(Date.now() + 10_000).toISOString();
  await page.goto("/execute?review=review%3Aaudit");
  await expect(page.getByRole("button", { name: "Approve exact plan" })).toBeEnabled();
  await page.clock.fastForward(11_000);
  await expect(page.getByRole("button", { name: "Approve exact plan" })).toBeDisabled();
  await expect(page.getByText("expired", { exact: true }).first()).toBeVisible();
  await page.goto("/");
  await page.goto("/dashboard?dashboard=activities");
  await expect(page.getByText("No unexpired deployment reviews need attention.", { exact: true })).toBeVisible();
  check("execute-11", "cross-cutting-16");
});

test("incomplete or failed receipts cannot authorize execution", async ({ page }) => {
  // Four receipt defects are checked through separate page reloads.
  test.setTimeout(60_000);
  const state = await fixture(page);
  await page.goto("/execute?review=review%3Aaudit");
  for (const defect of ["expiry", "readiness", "coverage", "receipt"]) {
    if (defect === "expiry") state.reviews[0].expires_at = "invalid-date";
    if (defect === "readiness") { state.reviews[0].expires_at = new Date(Date.now() + 300_000).toISOString(); state.reviews[0].receipt.readiness[0].outcome = "failed"; }
    if (defect === "coverage") { state.reviews[0].receipt.readiness[0].outcome = "passed"; state.reviews[0].receipt.previews[0].coverage_gaps = ["unresolved replacement"]; }
    if (defect === "receipt") state.reviews[0].receipt = null;
    await page.reload(); await expect(page.getByRole("button", { name: "Approve exact plan" })).toBeDisabled();
    await page.getByRole("tab", { name: "Hook-up flow", exact: true }).click();
    await expect(page.getByRole("button", { name: "Execute approved plan" })).toBeDisabled();
    await page.getByRole("tab", { name: "Exact plan and approval", exact: true }).click();
  }
  check("execute-12", "execute-13");
});

test("pending requests prevent overlapping actions and duplicate submissions", async ({ page }) => {
  const state = await fixture(page);
  for (const [plane, first, peers] of [
    ["control", "Create draft", ["Resolve effective", "Run simulation", "Activate"]],
    ["build", "Save manifest", ["Bind active controls", "Validate system", "Submit to CI"]],
    ["execute", "Prepare deployment", ["Approve exact plan", "Execute approved plan"]],
  ] as const) {
    const path = plane === "control" ? "/v1/control/drafts" : plane === "build" ? "/v1/build/systems" : "/v1/execute/deployment-reviews";
    let release!: () => void, observe!: () => void;
    const gate = new Promise<void>(resolve => { release = resolve; });
    const dispatched = new Promise<void>(resolve => { observe = resolve; });
    const held: { path: string; body: unknown }[] = [];
    const handler = async (route: Route) => {
      if (route.request().method() !== "POST" || new URL(route.request().url()).pathname !== path) return route.fallback();
      held.push({ path, body: route.request().postDataJSON() });
      observe(); await gate; await route.fallback();
    };
    await page.route("**/v1/**", handler);
    try {
      await page.goto(`/${plane}${plane === "execute" ? "?review=review%3Aaudit" : plane === "control" ? "?view=configure" : "?stage=compose"}`);
      if (plane === "control") await manifestField(page, "Control manifest");
      if (plane === "execute") await inspectAuditNomination(page);
      const command = page.getByRole("button", { name: first, exact: true });
      await expect(command).toBeEnabled();
      const completed = page.waitForResponse(response => response.request().method() === "POST" && new URL(response.url()).pathname === path);
      await command.click();
      await dispatched;
      await expect(command).toBeDisabled();
      if (plane === "execute") {
        await expect(page.getByRole("tab", { name: "Exact plan and approval", exact: true })).not.toHaveAttribute("aria-disabled", "true");
        for (const name of ["Hook-up flow", "Running", "Retiring", "Observability wiring"]) await expect(page.getByRole("tab", { name, exact: true })).toHaveAttribute("aria-disabled", "true");
        await expect(page.getByRole("button", { name: "Inspect second", exact: true })).toBeDisabled();
        expect(held[0].body).toEqual({ candidate_ref: "candidate:audit", target_ref: "target:reference" });
      } else {
        for (const name of peers) await expect(page.getByRole("button", { name, exact: true })).toBeDisabled();
      }
      expect(held).toHaveLength(1);
      release(); await completed;
      if (plane === "execute") {
        await expect(page.getByRole("tab", { name: "Exact plan and approval", exact: true })).toHaveAttribute("aria-selected", "true", { timeout: 5000 });
        await expect(page.getByRole("button", { name: /^Deployment review / })).toBeEnabled();
      } else await expect(command).toBeEnabled({ timeout: 5000 });
    } finally {
      release(); await page.unroute("**/v1/**", handler);
    }
  }
  expect(state.calls.filter((item: any) => item.method === "POST" && item.path === "/v1/control/drafts")).toHaveLength(1);
  check("control-13", "build-20", "execute-05");
});

for (const operation of ["prepare", "approve"] as const) {
  test(`a delayed ${operation} response preserves navigation and locks the workspace during dispatch`, async ({ page }) => {
    await fixture(page);
    const path = operation === "prepare"
      ? "/v1/execute/deployment-reviews"
      : "/v1/execute/deployment-reviews/review%3Aaudit/approval";
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    await page.route(`**${path}`, async route => {
      if (route.request().method() !== "POST") return route.fallback();
      await held;
      await route.fallback();
    });
    await page.goto("/execute?review=review%3Aaudit");
    if (operation === "prepare") await inspectAuditNomination(page);
    const completed = page.waitForResponse(response =>
      new URL(response.url()).pathname === path && response.request().method() === "POST");
    await page.getByRole("button", { name: operation === "prepare" ? "Prepare deployment" : "Approve exact plan", exact: true }).click();
    await expect(page.getByRole("button", { name: /^Authorized scope/ })).toBeDisabled();
    const open = page.getByRole("button", { name: "Open navigation", exact: true });
    if (await open.isVisible()) await open.click();
    await page.getByRole("navigation", { name: "Console navigation" }).getByRole("link", { name: "Dashboards", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Dashboards", exact: true })).toBeVisible();
    release();
    await completed;
    await expect(page.getByRole("button", { name: /^Authorized scope/ })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "All use cases", exact: true })).toBeEnabled();
    await expect(page).toHaveURL(/\/dashboard$/);
    await expect(page.getByRole("heading", { name: "Dashboards", exact: true })).toBeVisible();
  });
}

test("observer, mixed-scope actions and unassigned scopes have accurate affordances", async ({ page }) => {
  const state = await fixture(page, { session: { actions: ["fleet:read", "evidence:query"] } });
  await page.goto("/control?view=configure");
  await expect(page.getByText(/access restricted|not authorized|permission|not available/i).first()).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Control manifest" })).toHaveCount(0);
  await page.goto("/build?stage=compose");
  await expect(page.getByText(/access restricted|not authorized|permission|not available/i).first()).toBeVisible();
  for (const name of ["Save manifest", "Bind active controls", "Validate system", "Submit to CI"]) await expect(page.getByRole("button", { name, exact: true })).toHaveCount(0);
  await page.goto("/execute");
  await expect(page.getByRole("heading", { name: "Access restricted", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Prepare deployment", exact: true })).toHaveCount(0);
  expect(state.calls.some((call: any) => ["/v1/control/profiles", "/v1/build/systems", "/v1/execute/deployment-reviews"].includes(call.path))).toBe(false);
  state.session = { actions: ["control:read", "build:read", "execute:approve", "execute:promote"],
    console_roles: ["admin"], visible_sections: ["overview", "control", "build", "execute", "fleet", "releases"],
    action_scope_refs: { "control:read": [application, environment], "build:read": [application],
      "execute:approve": ["application:sandbox"], "execute:promote": ["application:sandbox"] } };
  await page.goto("/execute?review=review%3Aaudit");
  await expect(page.getByRole("heading", { name: "Access restricted", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve exact plan" })).toHaveCount(0);
  state.scopes = []; await page.reload();
  await expect(page.getByText("No authorized scopes are assigned.", { exact: false })).toBeVisible();
  await expect(page.getByRole("button", { name: "Prepare deployment" })).toHaveCount(0);
  check("cross-cutting-01", "cross-cutting-02", "cross-cutting-17");
});

test("server field validation and conflicts preserve editable input", async ({ page }) => {
  const state = await fixture(page); await page.goto("/build?stage=compose");
  const field = await manifestField(page, "System manifest"), original = await field.inputValue();
  state.fail = { path: "/v1/build/systems", method: "POST", status: 422,
    detail: [{ loc: ["body", "version"], msg: "Input should be greater than or equal to 1" }] };
  await page.getByRole("button", { name: "Save manifest" }).click();
  await expect(page.getByText("version: Input should be greater than or equal to 1", { exact: true })).toBeVisible();
  await expect(field).toHaveValue(original);
  state.fail = { path: "/v1/control/drafts", method: "POST", status: 422,
    detail: [{ loc: ["body", "version"], msg: "Input should be greater than or equal to 1" }] };
  await page.goto("/control?view=configure"); await openProfileBindings(page); await manifestField(page, "Control manifest"); await page.getByRole("button", { name: "Create draft" }).click();
  await expect(page.getByText("version: Input should be greater than or equal to 1", { exact: true })).toBeVisible();
  state.fail = null;
  await page.goto("/execute?review=review%3Aaudit");
  state.fail = { path: "/v1/execute/deployment-reviews/review%3Aaudit/approval", method: "POST", status: 409, detail: "Plan changed. Prepare a new review." };
  await page.getByRole("button", { name: "Approve exact plan" }).click();
  await expect(page.getByText("Plan changed. Prepare a new review.", { exact: true })).toBeVisible();
  check("control-05", "build-04", "cross-cutting-03", "cross-cutting-04");
});

test("release outputs, server/network errors, retry and empty state", async ({ page }) => {
  const state = await fixture(page); await page.goto("/releases");
  for (const output of ["AIGP 0.2.1", "release-source-audit", "signature:release-audit", "registry:audit"]) await expect(page.getByText(output, { exact: true })).toBeVisible();
  await expect(page.locator("pre")).toContainText("uv add aigp-agentic-harness==0.2.1");
  await expect(page.locator("pre")).toContainText("aigp-agentic-harness-delivery==0.2.1 aigp-agentic-harness-testing==0.2.1");
  for (const network of [false, true]) {
    state.fail = { path: "/v1/releases", status: 500, detail: "Service temporarily unavailable", network };
    await page.reload(); await expect(page.getByRole("button", { name: "Retry loading", exact: true })).toBeVisible();
    state.fail = null; await page.getByRole("button", { name: "Retry loading", exact: true }).click();
    await expect(page.getByText("AIGP 0.2.1", { exact: true })).toBeVisible();
  }
  state.releases = []; await page.reload();
  await expect(page.getByText("No SDK releases are published for this adopter.", { exact: true })).toBeVisible();
  check("releases-01", "releases-02", "releases-03", "releases-04", "releases-05", "releases-06", "releases-07", "cross-cutting-05", "cross-cutting-06", "cross-cutting-08");
});

test("every plane is keyboard accessible with no serious accessibility violations", async ({ page }) => {
  test.setTimeout(120_000);
  await fixture(page);
  // Axe reads computed colours, so a fade or transition in flight reports a mid-animation contrast.
  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const route of ["/", "/control", "/build", "/execute?review=review%3Aaudit", "/releases"]) {
    await page.goto(route); await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect.poll(() => page.evaluate(() => document.getAnimations()
      .filter(animation => animation.pending || animation.playState === "running").length)).toBe(0);
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
    test.info().annotations.push({ type: "a11y-findings", description: JSON.stringify({ route, violations: results.violations.map(item => ({ id: item.id, impact: item.impact, targets: item.nodes.map(node => node.target) })) }) });
    expect(results.violations.filter(item => ["critical", "serious"].includes(item.impact ?? "")),
      JSON.stringify(results.violations.map(item => ({ id: item.id, impact: item.impact, targets: item.nodes.map(node => node.target) })))).toEqual([]);
    await page.locator("#console-header").getByRole("link", { name: "AIGP", exact: true }).focus();
    await page.keyboard.press("Tab");
    expect(await page.evaluate(() => document.activeElement?.tagName)).not.toBe("BODY");
  }
  await page.getByRole("button", { name: /^Authorized scope/ }).focus();
  await page.keyboard.press("Space"); await page.keyboard.press("ArrowDown"); await page.keyboard.press("Enter");
  check(test.info().project.name === "desktop" ? "cross-cutting-10" : "cross-cutting-11", "cross-cutting-12");
});

test("all panes fit 320px, tablet and scaled text with long content", async ({ page }) => {
  test.setTimeout(120_000);
  await fixture(page);
  for (const width of [320, 768, 1440]) {
    await page.setViewportSize({ width, height: 950 });
    for (const route of ["/", "/control", "/build", "/execute?review=review%3Aaudit", "/releases"]) {
      await page.goto(route); await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      const offenders = overflow > 1 ? await page.evaluate(() => [...document.querySelectorAll<HTMLElement>("*")]
        .filter(node => { const bounds = node.getBoundingClientRect(); return bounds.width > 0 && bounds.right > document.documentElement.clientWidth + 1 && getComputedStyle(node).position !== "fixed"; })
        .map(node => ({ tag: node.tagName, className: node.className, width: Math.round(node.getBoundingClientRect().width), right: Math.round(node.getBoundingClientRect().right), text: node.textContent?.slice(0, 70) }))
        .slice(-20)) : [];
      expect(overflow, `${route}: ${JSON.stringify(offenders)}`).toBeLessThanOrEqual(1);
    }
  }
  for (const route of ["/", "/control", "/build", "/execute?review=review%3Aaudit", "/releases"]) {
    await page.goto(route); await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    const scale = await page.getByRole("heading", { level: 1 }).evaluate(heading => {
      const before = parseFloat(getComputedStyle(heading).fontSize);
      // Cloudscape uses explicit font sizes, so changing the body size alone
      // does not resize its text. Read all typography first, then double it.
      const sizes = [...document.querySelectorAll<HTMLElement>("*")].map(node => {
        const style = getComputedStyle(node);
        return { node, font: parseFloat(style.fontSize), line: parseFloat(style.lineHeight) };
      });
      for (const { node, font, line } of sizes) {
        node.style.setProperty("font-size", `${font * 2}px`, "important");
        if (Number.isFinite(line)) node.style.setProperty("line-height", `${line * 2}px`, "important");
      }
      return { before, after: parseFloat(getComputedStyle(heading).fontSize) };
    });
    expect(scale.after).toBe(scale.before * 2);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth), `${route}, doubled text`).toBeLessThanOrEqual(1);
  }
  check("cross-cutting-13", "cross-cutting-14", "cross-cutting-15");
});


test("loading and empty outputs remain understandable", async ({ page }) => {
  await fixture(page, { jobs: [], candidates: [], reviews: [], nominations: [], health: [], evidence: [] });
  let release!: () => void;
  const waiting = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/v1/scopes", async route => { await waiting; await route.fallback(); });
  await page.goto("/");
  await page.getByRole("button", { name: /^Authorized scope/ }).click();
  await expect(page.getByText("Loading workspaces", { exact: true })).toBeVisible();
  release(); await page.keyboard.press("Escape");
  await page.goto("/dashboard?dashboard=activities");
  for (const output of ["No unexpired deployment reviews need attention.", "No work has been requested in this scope."]) await expect(page.getByText(output, { exact: true })).toBeVisible();
  await page.goto("/execute"); await expect(page.getByRole("button", { name: "Prepare deployment", exact: true })).toBeDisabled();
  await expect(page.getByText("Ask a Builder to nominate a signed CI candidate for this target.", { exact: true })).toBeVisible();
  check("cross-cutting-07", "cross-cutting-08");
});
