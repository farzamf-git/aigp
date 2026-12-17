// Controller sections e2e (mocked API): menu, overview history and rollback, Universal controls tables and editor.
import { expect, test, type Page } from "@playwright/test";
import seed from "./seed.json" with { type: "json" };
// The account is built, not written (value-owners account-literals): a placeholder, never a real account.
const account = "1".repeat(12);

// Controller journey (plan WP CON-4) on controlled fixtures: every write is recorded and its body asserted.
const application = "application:reference", digest = `sha256:${"a".repeat(64)}`;
type Call = { method: string; path: string; body: any };

const proposal = (agent_id: string, summary: string, proposed_configuration: Record<string, unknown> = {}) => ({ agent_id, summary, proposed_configuration, status: "proposed",
  answer: null, recommendations: ["Keep the hub rule; add, never weaken."], cited_docs: ["docs/platform-planes.md"], rejected_citations: [], docs_pack_digest: null, evaluation: null,
  model_ref: "model:assistive", persona: "control", prompt_version: `${agent_id}@1` });

async function fixture(page: Page, { movedHead = false } = {}) {
  const profile = (version: number) => ({ ...structuredClone(seed.control_profiles[0]), version });
  const now = new Date().toISOString();
  const release = (ref: string, stage: string, evidence: string, updated: string) => ({
    release_ref: ref, candidate_ref: `candidate:${ref}`, application_ref: application, control_scope_ref: application, bundle_version: 1,
    bundle_digest: digest, kit_digest: digest, conformance_report_digest: digest, signature_ref: `signature:${ref}`, stage, evidence,
    submitted_by_ref: "builder:controlled", evidence_approved_by_ref: null, approved_by_ref: null, registry_records: {}, reason: null, version: 0, updated_at: updated, evidence_items: [],
  });
  const state = {
    mutations: [] as Call[], head: 1,
    profiles: [profile(1), profile(2)],
    activation: { version: 1, profile_ref: "control:reference@2", digest, activated_by_ref: "controller:controlled", authorization_decision_ref: "auth:controlled", activated_at: now, previous_profile_ref: "control:reference@1", evidence_refs: [] },
    events: [
      { event_ref: "event:1", scope_ref: application, profile_ref: "control:reference@1", action: "activated", actor_ref: "controller:first", authorization_decision_ref: "auth:1", observed_at: "2026-11-01T00:00:00Z", evidence_refs: [] },
      { event_ref: "event:2", scope_ref: application, profile_ref: "control:reference@2", action: "activated", actor_ref: "controller:second", authorization_decision_ref: "auth:2", observed_at: "2026-11-02T00:00:00Z", evidence_refs: [] },
    ],
    releases: [release("release:alpha", "candidate", "pending", "2026-11-03T00:00:00Z"), release("release:beta", "approved", "approved", "2026-11-02T00:00:00Z")],
  };
  const head = () => ({ scope_ref: application, version: state.head, bundle_ref: `bundle:hub@${state.head}`, bundle_digest: digest,
    signing_key_arn: `arn:aws:kms:us-west-2:${account}:alias/control-signing`, budgets: [], guardrails: { enabled: true, guardrails: [] }, gateway_budget: null, model_request: null,
    catalog: { key: "catalog/hub.json", sha256: digest, version_id: "v1" }, policies: null, configuration: { key: "configuration/hub.json", sha256: digest, version_id: "v1" },
    envelope: { key: "envelope/hub.json", sha256: digest, version_id: "v1" }, profile_ref: "control:reference@2", published_at: now, activation_version: 1 });
  const identityEntry = { capability: "identity", label: "Identity", schema_name: "BaseOidcAuthConfig", source_path: "agentic_harness/shared/identity/config.py", version: 1, status: "configured",
    apply_status: "recorded-for-certification", required: true, inherited: false, profile_refs: ["identity:console@1"], digest,
    configuration: { issuer: "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_example", audience: "console" },
    configuration_schema: { properties: { issuer: { type: "string" }, audience: { type: "string" } } },
    fields: [{ name: "issuer", label: "Issuer", type: "string", required: true, description: "", enum_values: [], default_value: null },
      { name: "audience", label: "Audience", type: "string", required: true, description: "", enum_values: [], default_value: null }] };
  await page.route("**/v1/**", async route => {
    const request = route.request(), path = new URL(request.url()).pathname, method = request.method();
    const body = request.postData() ? request.postDataJSON() : null;
    if (method !== "GET") state.mutations.push({ method, path, body });
    let result: unknown;
    if (path === "/v1/session") result = { subject: "controller:controlled", actions: ["*"], scope_refs: [application, "environment:reference"],
      action_scope_refs: null, console_roles: ["administrator"], visible_sections: ["overview", "control"] };
    else if (path === "/v1/scopes") result = seed.scopes;
    else if (path === "/v1/value-owners") result = [{ id: "hub", plane: "Control", module: null, what: "The hub catalog." }];
    else if (path === "/v1/control/profiles") result = state.profiles;
    else if (path === "/v1/control/activation") result = state.activation;
    else if (path === "/v1/control/events") result = state.events;
    else if (path === "/v1/control/bundles/head") result = head();
    else if (path === "/v1/control/releases") result = state.releases;
    else if (path === "/v1/control/configurations") result = { application_ref: application, configuration_digest: digest, governance_digest: digest, entries: [identityEntry], identity: {} };
    else if (path === "/v1/control/configurations/identity") result = { application_ref: application, configuration_digest: digest, governance_digest: digest, entries: [{ ...identityEntry, configuration: body.configuration }], identity: {} };
    else if (path === "/v1/control/policy-drafting") result = proposal("policy_drafting", "Test the payment rule as LOG_ONLY first.", { mode: "log_only", disburse_window: "1h" });
    else if (path === "/v1/control/drafts") result = { draft_ref: "draft:controlled", effective_digest: digest, manifest: body };
    else if (path.endsWith("/activate")) {
      if (movedHead || body.expected_head_version !== state.head)
        return route.fulfill({ status: 409, json: { detail: "The control bundle head moved since you edited. Reload and enforce again." } });
      state.head += 1; result = { ...state.activation, version: 2, profile_ref: "control:reference@3" };
    } else if (path.endsWith("/rollback")) { state.head += 1; result = { ...state.activation, version: 2, profile_ref: "control:reference@1" }; }
    else if (path.endsWith("/evidence/approve")) { state.releases[0] = { ...state.releases[0], evidence: "approved", version: 1 }; result = state.releases[0]; }
    else if (path.endsWith("/approve")) { state.releases[0] = { ...state.releases[0], stage: "approved", version: 2 }; result = state.releases[0]; }
    else if (path === "/v1/spokes/payments") result = { version: 1, spoke_id: "payments", display_name: "Payments", group_name: "spoke-payments", scope_ref: "spoke:payments",
      hub_scope_ref: application, owner_ref: "owner:payments", saga_ref: "aigp-saga:spoke:1", created_by_ref: "controller:controlled", created_at: now };
    else if (path === "/v1/spokes/payments/effective") result = { hub_ref: "bundle:hub@1", spoke_ref: "bundle:spoke@1", models: [{ model_id: "model:claude" }], tools: [], mcp_servers: [],
      ci_cd: { ci_required_gates: ["unit"], cd_stages: ["dev", "prod"], flow_steps: [] }, bundle: { evaluation_refs: ["evaluation:core@1"], security_standard_refs: [], denied_iam_actions: [],
        budgets: [{ level: "spoke", scope_ref: "spoke:payments", limit_usd: "2000", breach_action: "throttle", requests_per_minute: null, tokens_per_minute: null }],
        guardrails: [{ guardrail_identifier: "pii-strict", version: "3" }], stages: ["dev", "prod"] } };
    else if (path === "/v1/spokes/retail") result = { version: 1, spoke_id: "retail", display_name: "Retail Banking", group_name: "aigp-spoke-retail", scope_ref: "spoke:retail",
      hub_scope_ref: application, owner_ref: "owner:raj", saga_ref: "aigp-saga:spoke:2", created_by_ref: "controller:controlled", created_at: now };
    else if (path === "/v1/spokes/retail/effective") return route.fulfill({ status: 409, json: { detail: "The spoke has no published bundle yet." } });
    else if (path === "/v1/spokes") result = { version: 1, spoke_id: body.spoke_id, display_name: body.display_name, group_name: `aigp-spoke-${body.spoke_id}`, scope_ref: `spoke:${body.spoke_id}`,
      hub_scope_ref: body.hub_scope_ref, owner_ref: body.owner_ref, saga_ref: "aigp-saga:spoke:2", created_by_ref: "controller:controlled", created_at: now };
    else if (path === "/v1/control/releases/evidence-review") result = proposal("evidence_review", "Meets the CI gates via the conformance report; missing the Tier 2 evaluation.");
    else if (path === "/v1/control/drafts/contradiction-check") result = proposal("contradiction_check", "tool:not-in-hub is not in the hub catalog, so the spoke would widen the hub.", { picks: ["model:claude"] });
    else if (path === "/v1/spokes/payments/bundle") {
      if (body.catalog.picks.includes("tool:not-in-hub"))
        return route.fulfill({ status: 422, json: { detail: { code: "spoke_bundle_refused", findings: [{ path: "catalog.picks[1]", reason: "tool:not-in-hub is not in the hub catalog" }] } } });
      result = { ...head(), scope_ref: "spoke:payments", version: 2 };
    } else if (method === "GET") result = [];
    else return route.fulfill({ status: 404, json: { detail: `Controlled route missing: ${method} ${path}` } });
    return route.fulfill({ json: result });
  });
  return state;
}

test("the Controller menu lists the five Controller sections", async ({ page }) => {
  await fixture(page); await page.goto("/controller/overview");
  await expect(page.getByRole("heading", { name: "Controller overview", exact: true })).toBeVisible();
  if ((page.viewportSize()?.width ?? 1280) < 688) await page.getByRole("button", { name: "Open navigation", exact: true }).click(); // collapsed below 688px
  const navigation = page.getByRole("navigation", { name: "AIGP workspaces", exact: true });
  for (const name of ["Controller overview", "Universal controls", "Spoke controls", "Registry", "Candidate reviews"])
    await expect(navigation.getByRole("link", { name, exact: true })).toBeVisible();
});

test("Overview shows history newest first, waiting approvals and rolls back", async ({ page }) => {
  const state = await fixture(page); await page.goto("/controller/overview");
  await expect(page.getByRole("heading", { name: "Controller overview", exact: true })).toBeVisible();
  const rows = page.getByRole("table").first().getByRole("row");
  await expect(rows.nth(1)).toContainText("controller:second");
  await expect(rows.nth(2)).toContainText("controller:first");
  await expect(page.getByText("Version 1", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Roll back to version 1", exact: true }).click();
  await expect.poll(() => state.mutations.map(item => item.path)).toEqual(["/v1/control/profiles/control%3Areference%401/rollback"]);
  expect(state.mutations[0].body).toEqual({ scope_ref: application });
});

const edited = (identity: string, audience = "console") => JSON.stringify({ profile: { identity_profile_ref: identity },
  configuration: { identity: { issuer: "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_example", audience } } });

test("Universal controls: the typed tables and the JSON editor show the same value", async ({ page }) => {
  await fixture(page); await page.goto("/controller/universal");
  const tabs = page.getByRole("tablist", { name: "Controls" });
  for (const name of ["Identity", "Models", "Tools and agents", "MCP servers", "Memory", "KMS", "Storage", "Sinks", "Policies", "Guardrails", "Interceptors",
    "Budgets and resilience", "Quality bars", "Security standards", "CI/CD baseline", "AIGP best practices"]) await expect(tabs.getByRole("tab", { name, exact: true })).toBeAttached();
  const editor = page.getByRole("textbox", { name: "Edit Identity", exact: true });
  await expect(editor).toHaveValue(/identity:console@1/);
  await editor.fill(edited("identity:stricter@2"));
  await expect(page.getByRole("row").filter({ hasText: "identity_profile_ref" })).toContainText("identity:stricter@2");
  await expect(page.getByRole("tab", { name: "KMS", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Discard edit", exact: true }).click();
  await page.getByRole("tab", { name: "KMS", exact: true }).click();
  const arn = page.getByRole("row").filter({ hasText: "signing_key_arn" });
  await expect(arn).toContainText(`arn:aws:kms:us-west-2:${account}:alias/control-signing`);
  await expect(arn).toContainText("Format valid");
  await expect(arn).toContainText("Region and existence not checked");
});

test("Universal controls: Edit then Enforce sends the head version edited on", async ({ page }) => {
  const state = await fixture(page); await page.goto("/controller/universal");
  const editor = page.getByRole("textbox", { name: "Edit Identity", exact: true });
  await expect(editor).toHaveValue(/identity:console@1/);
  await editor.fill(edited("identity:stricter@2"));
  await page.getByRole("button", { name: "Enforce", exact: true }).click();
  await expect(page.getByText("Enforced control:reference@3.")).toBeVisible();
  expect(state.mutations.map(item => item.path)).toEqual(["/v1/control/drafts", "/v1/control/drafts/draft%3Acontrolled/activate"]);
  expect(state.mutations[0].body).toMatchObject({ version: 3, identity_profile_ref: "identity:stricter@2" });
  expect(state.mutations[1].body).toEqual({ expected_digest: digest, expected_head_version: 1 });
});

test("Universal controls: an owner configuration edit records it through the guarded PUT", async ({ page }) => {
  const state = await fixture(page); await page.goto("/controller/universal");
  const editor = page.getByRole("textbox", { name: "Edit Identity", exact: true });
  await expect(editor).toHaveValue(/identity:console@1/);
  await editor.fill(edited("identity:console@1", "console-strict"));
  await page.getByRole("button", { name: "Enforce", exact: true }).click();
  await expect(page.getByText("Recorded identity configuration for certification.")).toBeVisible();
  expect(state.mutations.map(item => [item.method, item.path, item.body])).toEqual([["PUT", "/v1/control/configurations/identity", {
    expected_version: 1, expected_governance_digest: digest, configuration: { issuer: "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_example", audience: "console-strict" } }]]);
});

test("Universal controls: Policy Drafting drafts, Apply puts it in the editor, Enforce publishes it", async ({ page }) => {
  const state = await fixture(page); await page.goto("/controller/universal");
  await page.getByRole("tab", { name: "Policies", exact: true }).click();
  await page.getByRole("textbox", { name: "Ask the Policy Drafting agent", exact: true }).fill("Log the payment rule only.");
  await page.getByRole("button", { name: "Ask the agent", exact: true }).click();
  await expect(page.getByText("Test the payment rule as LOG_ONLY first.")).toBeVisible();
  await page.getByRole("button", { name: "Apply to the editor", exact: true }).click();
  await expect(page.getByText("Not part of this tab, so not applied: disburse_window.", { exact: false })).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Edit Policies", exact: true })).toHaveValue(/"mode": "log_only"/);
  await page.getByRole("button", { name: "Enforce", exact: true }).click();
  await expect(page.getByText("Enforced control:reference@3.")).toBeVisible();
  expect(state.mutations[0]).toEqual({ method: "POST", path: "/v1/control/policy-drafting", body: { persona: "control", scope_ref: application, question: "Policies control: Log the payment rule only." } });
  expect(state.mutations[1].body).toMatchObject({ mode: "log_only", version: 3 });
});

test("Universal controls: Enforce on a moved head shows the 409 and a reload", async ({ page }) => {
  await fixture(page, { movedHead: true }); await page.goto("/controller/universal");
  await page.getByRole("textbox", { name: "Edit Identity", exact: true }).fill(edited("identity:stricter@2"));
  await page.getByRole("button", { name: "Enforce", exact: true }).click();
  await expect(page.getByText("The control bundle head moved since you edited.", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Reload controls", exact: true }).click();
  await expect(page.getByRole("textbox", { name: "Edit Identity", exact: true })).toHaveValue(/identity:console@1/);
});

test("Spoke controls: inherited items are locked and the contradiction check gates Confirm", async ({ page }) => {
  const state = await fixture(page); await page.goto("/controller/spokes");
  await page.getByRole("textbox", { name: "Spoke ID", exact: true }).fill("payments");
  await page.getByRole("button", { name: "Open spoke", exact: true }).click();
  await expect(page.getByRole("row").filter({ hasText: "evaluation:core@1" })).toContainText("Locked by the hub");
  const confirm = page.getByRole("button", { name: "Confirm", exact: true });
  await expect(confirm).toBeDisabled();
  await page.getByRole("textbox", { name: "Hub item ID", exact: true }).fill("tool:not-in-hub");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await confirm.click();
  await expect(page.getByText("catalog.picks[1]: tool:not-in-hub is not in the hub catalog")).toBeVisible();
  expect(state.mutations[0].body).toMatchObject({ expected_hub_ref: "bundle:hub@1", catalog: { level: "spoke", picks: ["model:claude", "tool:not-in-hub"] } });
});

test("Spoke controls: create a spoke end to end, then open it", async ({ page }) => {
  const state = await fixture(page); await page.goto("/controller/spokes");
  await page.getByRole("textbox", { name: "New spoke ID", exact: true }).fill("retail");
  await page.getByRole("textbox", { name: "Display name", exact: true }).fill("Retail Banking");
  await page.getByRole("textbox", { name: "Spoke owner", exact: true }).fill("owner:raj");
  await page.getByRole("button", { name: "Create spoke", exact: true }).click();
  await expect(page.getByText("Spoke Retail Banking created with group aigp-spoke-retail.")).toBeVisible();
  expect(state.mutations[0]).toEqual({ method: "POST", path: "/v1/spokes", body: { spoke_id: "retail", display_name: "Retail Banking", owner_ref: "owner:raj", hub_scope_ref: application } });
  await expect(page.getByText("The spoke has no published bundle yet.")).toBeVisible();
  await expect(page.getByText("aigp-spoke-retail", { exact: true })).toBeVisible();
});

test("Spoke controls: the Contradiction Check agent explains a refusal and its fix applies to the draft", async ({ page }) => {
  const state = await fixture(page); await page.goto("/controller/spokes");
  await page.getByRole("textbox", { name: "Spoke ID", exact: true }).fill("payments");
  await page.getByRole("button", { name: "Open spoke", exact: true }).click();
  await page.getByRole("textbox", { name: "Hub item ID", exact: true }).fill("tool:not-in-hub");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await page.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect(page.getByText("catalog.picks[1]: tool:not-in-hub is not in the hub catalog")).toBeVisible();
  await page.getByRole("button", { name: "Ask the agent", exact: true }).click();
  await expect(page.getByText("so the spoke would widen the hub.", { exact: false })).toBeVisible();
  expect(state.mutations[1]).toMatchObject({ path: "/v1/control/drafts/contradiction-check", body: { persona: "control", scope_ref: "spoke:payments" } });
  expect(state.mutations[1].body.question).toContain("The deterministic check refused");
  await page.getByRole("button", { name: "Apply suggested fix", exact: true }).click();
  await expect(page.getByText("Applied to the draft: picks.", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect(page.getByText("Spoke bundle version 2 published.")).toBeVisible();
  expect(state.mutations[2].body.catalog.picks).toEqual(["model:claude"]);
});

test("Spoke controls: a budget addition edited in JSON shows in the table and publishes as rules", async ({ page }) => {
  const state = await fixture(page); await page.goto("/controller/spokes");
  await page.getByRole("textbox", { name: "Spoke ID", exact: true }).fill("payments");
  await page.getByRole("button", { name: "Open spoke", exact: true }).click();
  const editor = page.getByRole("textbox", { name: "Edit spoke additions", exact: true });
  const value = JSON.parse(await editor.inputValue());
  value.budgets[0].limit_usd = "1500";
  await editor.fill(JSON.stringify(value));
  await expect(page.getByRole("row").filter({ hasText: "budgets[0].limit_usd" })).toContainText("1500");
  await page.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect(page.getByText("Spoke bundle version 2 published.")).toBeVisible();
  expect(state.mutations[0].body.rules).toMatchObject({ budgets: [{ limit_usd: "1500" }], guardrails: [{ guardrail_identifier: "pii-strict" }], stages: ["dev", "prod"] });
});

test("Registry filters, sorts and views a release", async ({ page }) => {
  await fixture(page); await page.goto("/controller/registry");
  await expect(page.getByRole("row")).toHaveCount(3);
  await page.getByRole("searchbox", { name: "Filter releases" }).fill("beta");
  await expect(page.getByRole("row")).toHaveCount(2);
  await page.getByRole("button", { name: "View release:beta", exact: true }).click();
  await expect(page.getByRole("heading", { name: "release:beta", exact: true })).toBeVisible();
});

test("Candidate reviews: Accept evidence, then Approve", async ({ page }) => {
  const state = await fixture(page); await page.goto("/controller/reviews");
  await expect(page.getByRole("button", { name: "Approve", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Accept", exact: true }).click();
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await expect(page.getByText("No candidate is waiting for review.")).toBeVisible();
  expect(state.mutations.map(item => [item.path, item.body])).toEqual([
    ["/v1/control/releases/release%3Aalpha/evidence/approve", { expected_version: 0 }],
    ["/v1/control/releases/release%3Aalpha/approve", { expected_version: 1 }],
  ]);
});

test("Candidate reviews: the Evidence Review agent drafts the review into the reason; the decision stays with you", async ({ page }) => {
  const state = await fixture(page); await page.goto("/controller/reviews");
  await page.getByRole("button", { name: "Ask the agent", exact: true }).click();
  await expect(page.getByText("missing the Tier 2 evaluation.", { exact: false }).first()).toBeVisible();
  await page.getByRole("button", { name: "Apply", exact: true }).click();
  await expect(page.getByRole("textbox", { name: "Reason to send back release:alpha", exact: true })).toHaveValue(/missing the Tier 2 evaluation/);
  expect(state.mutations).toHaveLength(1);
  expect(state.mutations[0]).toMatchObject({ path: "/v1/control/releases/evidence-review", body: { persona: "control", scope_ref: application } });
  expect(state.mutations[0].body.question).toContain("release:alpha");
});
