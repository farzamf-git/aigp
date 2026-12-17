/** Controlled browser fixtures only. These do not establish AWS/provider-live evidence. */
import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const app = "application:controlled", env = "environment:controlled", org = "organisation:controlled";
const digest = "sha256:" + "a".repeat(64);
const prefix = `/v1/onboarding/applications/${encodeURIComponent(app)}/environments/${encodeURIComponent(env)}`;
type Role = "allocator" | "builder" | "operator" | "observer";
type Call = { path: string; method: string; body: any; key?: string; url: URL };

async function choose(page: Page, label: string, option: string) {
  await page.getByRole("button", { name: new RegExp(`^${label}(?: |$)`) }).click();
  const escaped = option.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const selected = page.getByRole("option", { name: new RegExp(`^${escaped}(?:\\s|$)`) });
  await expect(selected).toBeVisible();
  const popup = page.locator('[data-open="true"]').filter({ has: selected });
  if (await popup.count()) await expect.poll(() => popup.evaluate(element => element.getAnimations({ subtree: true })
    .filter(animation => animation.pending || animation.playState === "running").length)).toBe(0);
  await selected.click();
}

async function fixture(page: Page, role: Role, { fullReads = false, noScopes = false, noServices = false, allocatedScope = false, temporalEnvironmentGrant = true, secondWorkspace = false } = {}) {
  const now = new Date().toISOString();
  const future = new Date(Date.now() + 300_000).toISOString();
  const stale = new Date(Date.now() - 60_000).toISOString();
  const head = (ref: string, revision = 1) => ({
    schema_version: "aigp.onboarding.v1", ref, scope_ref: allocatedScope ? "onboarding-scope:controlled" : app, revision,
    created_at: now, updated_at: now, created_by_ref: "principal:controlled", updated_by_ref: "principal:controlled",
  });
  const observed = (value: any, availability = "available", expires = future) => ({
    value, observation: { availability, source_ref: "source:controlled", observed_at: now, expires_at: expires,
      reason_code: availability === "available" ? null : "SOURCE_NOT_CONNECTED", verification_ref: null },
  });
  const actions = role === "allocator" ? ["onboarding:allocate"] : role === "builder"
    ? ["onboarding:read", "onboarding:draft", "onboarding:validate", "onboarding:plan", "contracts:read"]
    : role === "operator" ? ["onboarding:read", "onboarding:plan", "onboarding:approve", "onboarding:apply", "onboarding:reconcile"]
    : ["onboarding:read", "temporal:read", "temporal:execution:read",
      ...(fullReads ? ["temporal:history:read", "temporal:metadata:query", "evidence:query"] : [])];
  const authorityScope = allocatedScope ? "onboarding-scope:controlled" : app;
  const grantedScopes = allocatedScope ? [authorityScope] : [app, env, ...(secondWorkspace ? ["application:second-controlled"] : [])];
  const scopes = role === "allocator" || noScopes ? [] : allocatedScope ? [
    { scope_type: "application", safe_ref: authorityScope, display_name: "Controlled allocated application",
      security_domain_ref: "security-domain:controlled", environment: env, application_ref: app, environment_ref: env },
  ] : [
    { scope_type: "application", safe_ref: app, display_name: "Controlled application", security_domain_ref: "security-domain:controlled", environment: env },
    ...(secondWorkspace ? [{ scope_type: "application", safe_ref: "application:second-controlled", display_name: "Second controlled application", security_domain_ref: "security-domain:controlled", environment: env }] : []),
    { scope_type: "environment", safe_ref: env, display_name: "Controlled environment", security_domain_ref: "security-domain:controlled", environment: env },
  ];
  const calls: Call[] = [], unknown: string[] = [], errors: string[] = [], keyWarnings: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", message => { if (message.type() === "error" && message.text().includes('Each child in a list')) keyWarnings.push(message.text()); });
  const draftValues = {
    source_revision: "source:controlled", sdk_release_ref: "release:aigp@0.3.0",
    selected_capability_ids: ["gateway"], system_manifest_ref: "system-manifest:controlled",
    owner_configuration_draft_refs: [], requested_service_refs: [], partner_mode: "not_applicable",
  };
  let draft: any = { ...head("draft:controlled"), application_ref: app, environment: env,
    values: draftValues, draft_state: "editing", validation_ref: null };
  let plan: any = { plan: { ...head("plan:controlled"), plan_digest: digest, purpose: "registration", effects: [
    { effect_id: "owned-route", owner: "gateway", action: "gateway:register", target_binding_ref: "route:controlled" },
  ] }, status: { ...head("plan-status:controlled"), plan_ref: "plan:controlled", plan_digest: digest,
    state: "ready", approval_ref: null }, status_revision: 1, eligibility: "ready" };
  const coordination: any = {
    ...head("coordination-review:controlled"), review_digest: digest,
    owner_evidence: {
      scope_ref: authorityScope, effect_class: "application-acceptance", original_outcome: "unresolved",
      acceptance_binding: { domain: "application-acceptance", scope_ref: authorityScope, application_ref: app,
        environment: env, shared_resource_ref: "shared-resource:controlled" },
      classification_verified: true, financial_obligations_preserved: true, legacy_records_preserved: true,
      old_dispatch_excluded: true, participating_writers_excluded: true, observed_at: now, expires_at: future,
      owner_ref: "owner:shared-resource", evidence_artifact: { artifact_ref: "artifact:owner-proof" }, legacy_snapshot_digest: digest,
    },
    legacy: { operation_ref: "operation:original-uncertain", effect_ref: "effect:original-uncertain" },
  };
  const execution: any = {
    execution_binding_ref: "execution:controlled", workflow_id: "workflow:controlled", run_id: "run:exact-controlled",
    workflow_type: "ControlledWorkflow", native_status: observed("running"), domain_state: observed(null, "not_connected"),
    snapshot_ref: "snapshot:controlled", snapshot_digest: digest,
    release: { release_ref: "release:controlled", sdk_release_ref: "release:aigp@0.3.0", build_id: "build:controlled" },
    verification_refs: ["verification:exact-run"],
  };
  const service: any = {
    service_binding_ref: "temporal-service:controlled", owner_ref: "owner:platform", ownership: "shared",
    provider_label: "Controlled Temporal", location_label: "Controlled location",
    connection: observed(null, "not_connected"), observed_versions: observed({ server: "controlled-version" }, "available", stale),
    namespaces: [{ namespace_binding_ref: "namespace:controlled", namespace_name: "controlled-app",
      aggregate_scope: "shared_namespace", queue_binding_refs: ["queue:controlled"], observation: observed(null).observation }],
  };
  await page.route("**/v1/**", async route => {
    const request = route.request(), url = new URL(request.url()), path = decodeURIComponent(url.pathname);
    const body = request.postData() ? request.postDataJSON() : null;
    calls.push({ path, method: request.method(), body, key: request.headers()["idempotency-key"], url });
    let result: any;
    if (path === "/v1/session") result = {
      subject: `principal:controlled:${role}`, actions, scope_refs: role === "allocator" ? [org] : grantedScopes,
      action_scope_refs: Object.fromEntries(actions.map(action => [action, role === "allocator" ? [org]
        : allocatedScope && action.startsWith("temporal:") && temporalEnvironmentGrant ? [authorityScope, env] : grantedScopes])),
      console_roles: [role === "allocator" ? "admin" : role], visible_sections: ["overview", "onboarding", "temporal"],
    };
    else if (path === "/v1/scopes") result = scopes;
    else if (path === "/v1/onboarding/allocation-policies") result = { items: [{
      policy_ref: "policy:controlled", organisation_ref: org, environment: env,
      security_domain_ref: "security-domain:controlled", permitted_owner_refs: ["owner:controlled"],
      permitted_repository_refs: ["repository:controlled"], permitted_data_classification_refs: ["classification:synthetic"],
      platform_baseline_ref: "baseline:controlled", platform_baseline_version: 1,
      platform_baseline_digest: digest, source_policy_ref: "source-policy:controlled",
    }], next_cursor: null };
    else if (path === "/v1/onboarding/applications" && request.method() === "POST") result = {
      ...head("application:new-controlled"), application_ref: "application:new-controlled",
      ...body.payload, registration_state: "allocated",
    };
    else if (path === decodeURIComponent(prefix)) result = {
      binding: { ...head("binding:controlled"), application_ref: app, environment: env, desired_generation: 2,
        platform_baseline_ref: "baseline:platform", platform_baseline_version: 1, platform_baseline_digest: digest,
        application_baseline_ref: "baseline:application", application_baseline_digest: digest, service_allocations: [] },
      admission: { ...head("admission:controlled"), state: "quarantined" }, evidence_class: "configured",
      ordinary_traffic_verified: false, conditions: [],
    };
    else if (path === `/v1/onboarding/applications/application:second-controlled/environments/${env}`) result = {
      binding: { ...head("binding:second-controlled"), application_ref: "application:second-controlled", environment: env,
        platform_baseline_ref: "baseline:second-platform", platform_baseline_version: 1, platform_baseline_digest: digest,
        application_baseline_ref: "baseline:second-application", application_baseline_digest: digest, service_allocations: [] },
      admission: { ...head("admission:second-controlled"), state: "quarantined" }, evidence_class: "configured",
      ordinary_traffic_verified: false, conditions: [],
    };
    else if (path.endsWith("/schema-inventory")) result = { schemas: [{
      schema_ref: "schema:controlled-interface", owner: "contracts", schema_digest: digest,
      schema_definition: { type: "object", properties: { case_ref: { type: "string" } }, required: ["case_ref"] },
    }] };
    else if (path.endsWith("/drafts") && request.method() === "GET") result = { items: path.includes("application:second-controlled") ? [] : [draft], next_cursor: null };
    else if (path.endsWith("/drafts") && request.method() === "POST") {
      draft = { ...draft, values: body.payload };
      result = draft;
    } else if (path.endsWith("/drafts/draft:controlled") && request.method() === "PATCH") {
      draft = { ...draft, values: body.payload, revision: draft.revision + 1 }; result = draft;
    } else if (path.endsWith("/drafts/draft:controlled/validate")) {
      draft = { ...draft, revision: draft.revision + 1, draft_state: "validated", validation_ref: "snapshot:controlled" };
      result = { ...head("snapshot:controlled"), snapshot_digest: digest };
    } else if (path.endsWith("/drafts/draft:controlled")) result = draft;
    else if (path.endsWith("/coordination/reviews/coordination-review:controlled")) result = coordination;
    else if (path.endsWith("/plans") && request.method() === "POST") result = plan;
    else if (path.endsWith("/plans/plan:controlled/approval")) {
      if (body.subject_ref !== plan.status.ref || body.expected_revision !== plan.status_revision)
        return route.fulfill({ status: 409, json: { detail: "Plan status subject/revision changed." } });
      plan = { ...plan, status: { ...plan.status, revision: 2, state: "approved", approval_ref: "approval:controlled" },
        status_revision: 2, eligibility: "approved" }; result = plan;
    } else if (path.endsWith("/plans/plan:controlled/apply")) {
      if (body.subject_ref !== plan.status.ref || body.expected_revision !== 2)
        return route.fulfill({ status: 409, json: { detail: "Plan status subject/revision changed." } });
      result = { ...head("operation:controlled"), state: "queued", plan_ref: plan.plan.ref, plan_digest: digest };
    } else if (path.endsWith("/plans/plan:controlled")) result = plan;
    else if (path.endsWith("/operations/operation:controlled")) result = {
      operation: { ...head("operation:controlled", 4), state: "reconciliation_required",
        plan_ref: plan.plan.ref, plan_digest: digest },
      status_revision: 4, effects: [{ ref: "effect:controlled", effect_id: "owned-route", state: "uncertain", verification_refs: [] }],
      undispatched_effect_refs: [],
    };
    else if (path.endsWith("/operations/operation:controlled/reconcile")) result = {
      ...head("operation:controlled", 4), state: "reconciliation_required", plan_ref: plan.plan.ref, plan_digest: digest,
    };
    else if (path === "/v1/assistant/proposals") result = {
      proposal_ref: "proposal:controlled", section: body.section, application_ref: body.application_ref,
      source: "guided", model_ref: null, summary: "Controlled scoped guidance only.", recommendations: ["Inspect current evidence."],
      proposed_configuration: {}, configuration_format: "json", applies_automatically: false, can_apply: false,
      required_action: null, context_digest: digest, observed_at: now, limitation: "Controlled fixture; no provider live outcome.",
    };
    else if (path === "/v1/operations/temporal/services") result = noServices ? [] : [service];
    else if (path.endsWith("/namespaces/namespace:controlled/queues")) result = [{
      queue_binding_ref: "queue:controlled", namespace_binding_ref: "namespace:controlled", queue_name: "controlled-queue",
      task_type: "workflow", backlog_count: observed(null, "not_connected"), oldest_age_seconds: observed(null, "not_connected"),
      arrival_per_second: observed(null, "not_connected"), dispatch_per_second: observed(null, "not_connected"),
      growth_per_second: observed(null, "not_connected"), coverage: "partial", pollers: [],
    }];
    else if (path === "/v1/operations/temporal/workers") result = [{
      worker_version_ref: "worker-version:controlled", compute_binding_ref: "compute:controlled",
      intended: { build_id: "build:intended" }, observed: observed({ build_id: "build:obsolete" }, "available", stale),
      routing: observed(null, "not_connected"), task_state: observed("running"),
      usable: observed(null, "not_connected"),
    }];
    else if (path === "/v1/operations/temporal/executions") result = {
      items: [{ ...execution, workflow_id: url.searchParams.has("cursor") ? "workflow:page-two" : execution.workflow_id }],
      next_cursor: url.searchParams.has("cursor") ? null : "cursor:controlled-run-page", has_more: !url.searchParams.has("cursor"), coverage: "partial",
    };
    else if (path.endsWith("/executions/execution:controlled/history")) result = {
      items: [{ event_id: url.searchParams.has("cursor") ? 2 : 1, event_type: "WORKFLOW_EXECUTION_STARTED",
        event_time: now, safe_outcome_code: null, evidence_refs: [], redacted: true }],
      next_cursor: url.searchParams.has("cursor") ? null : "cursor:controlled-history-page",
      has_more: !url.searchParams.has("cursor"), coverage: "redacted",
    };
    else if (path.endsWith("/executions/execution:controlled/metadata")) result = { domain_state: observed("Controlled safe metadata") };
    else if (path.endsWith("/executions/execution:controlled/links")) result = [
      { kind: "traces", availability: "not_connected", url: null, reason_code: "SOURCE_NOT_CONNECTED" },
    ];
    else if (path.endsWith("/executions/execution:controlled")) result = execution;
    else {
      unknown.push(`${request.method()} ${path}`);
      return route.fulfill({ status: 404, json: { detail: "Controlled fixture endpoint is unavailable." } });
    }
    return route.fulfill({ json: result });
  });
  return { calls, unknown, errors, coordination, keyWarnings };
}

async function openSavedDraft(page: Page) {
  await choose(page, "Saved onboarding draft", "draft:controlled");
}

async function openActivationIntent(page: Page) {
  await page.goto("/onboarding");
  await expect(page.getByRole("heading", { name: "Admission and inherited controls", exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "3 · Review and apply", exact: true }).click();
  await choose(page, "Onboarding plan purpose", "activation");
  await page.getByRole("textbox", { name: "Reviewed subject and plan intent", exact: true }).fill(JSON.stringify({
    purpose: "activation", subject: { kind: "effective-binding-snapshot", snapshot_ref: "snapshot:controlled", snapshot_digest: digest },
    allow_removals: false, allow_replacements: false,
  }));
}

test("Operator selects an exact scoped shared-resource review; planning does not create an owner grant", async ({ page }, testInfo) => {
  const state = await fixture(page, "operator", { allocatedScope: true });
  await openActivationIntent(page);
  await page.getByRole("textbox", { name: "Saved shared-resource review reference", exact: true }).fill("coordination-review:controlled");
  await expect(page.getByRole("button", { name: "Prepare read-only plan", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Load saved review", exact: true }).click();
  await expect(page.getByText("Review selected", { exact: true })).toBeVisible();
  await expect(page.getByText("shared-resource:controlled", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Review evidence and preserved lineage", exact: true }).click();
  await expect(page.getByText("operation:original-uncertain", { exact: true })).toBeVisible();
  await expect(page.getByText(/Original outcome remains unresolved/)).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("shared-resource-review.png"), fullPage: true });
  await page.getByRole("button", { name: "Prepare read-only plan", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Exact plan", exact: true })).toBeVisible();
  const read = state.calls.find(call => call.path.endsWith("/coordination/reviews/coordination-review:controlled"))!;
  expect(read.path).toBe(decodeURIComponent(prefix) + "/coordination/reviews/coordination-review:controlled");
  expect(read.method).toBe("GET");
  expect(state.calls.find(call => call.path.endsWith("/coordination/plans"))!.body).toEqual({
    schema_version: "aigp.onboarding.v1", expected_revision: 0, payload: {
      purpose: "activation", subject: { kind: "effective-binding-snapshot", snapshot_ref: "snapshot:controlled", snapshot_digest: digest },
      allow_removals: false, allow_replacements: false, coordination_review_ref: "coordination-review:controlled",
    },
  });
  expect(state.calls.filter(call => call.method !== "GET").map(call => call.path)).toEqual([decodeURIComponent(prefix) + "/coordination/plans"]);
  await page.getByRole("textbox", { name: "Approval reason code", exact: true }).fill("reviewed_current_owner_grant");
  await page.getByRole("button", { name: "Approve exact digest", exact: true }).click();
  await expect(page.getByRole("button", { name: "Apply approved plan", exact: true })).toBeEnabled();
  expect(state.calls.find(call => call.path.endsWith("/approval"))!.body).toMatchObject({
    subject_ref: "plan-status:controlled", expected_revision: 1,
    payload: { plan_digest: digest, decision: "approve", reason_code: "reviewed_current_owner_grant" },
  });
  const violations = (await new AxeBuilder({ page }).analyze()).violations.filter(item => ["serious", "critical"].includes(item.impact ?? ""));
  expect(violations).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
  expect(state.keyWarnings).toEqual([]);
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
});

test("Empty or cleared shared-resource selection preserves ordinary activation planning", async ({ page }) => {
  const state = await fixture(page, "operator");
  await openActivationIntent(page);
  await page.getByRole("textbox", { name: "Saved shared-resource review reference", exact: true }).fill("coordination-review:unloaded");
  await expect(page.getByRole("button", { name: "Prepare read-only plan", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Use standard planning", exact: true }).click();
  await page.getByRole("button", { name: "Prepare read-only plan", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Exact plan", exact: true })).toBeVisible();
  const call = state.calls.find(item => item.method === "POST" && item.path.endsWith("/plans"))!;
  expect(call.path).toBe(decodeURIComponent(prefix) + "/plans");
  expect(call.body.payload.purpose).toBe("activation");
  expect(call.body.payload).not.toHaveProperty("coordination_review_ref");
  expect(state.calls.some(item => item.path.includes("/coordination/"))).toBe(false);
  expect(state.keyWarnings).toEqual([]);
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
});

for (const condition of ["expired", "foreign-scope", "malformed-date"] as const) {
  test(`Shared-resource ${condition} review cannot enable a plan or reveal foreign details`, async ({ page }) => {
    const state = await fixture(page, "operator");
    if (condition === "expired") {
      state.coordination.owner_evidence.observed_at = new Date(Date.now() - 120_000).toISOString();
      state.coordination.owner_evidence.expires_at = new Date(Date.now() - 60_000).toISOString();
    } else if (condition === "foreign-scope") {
      state.coordination.scope_ref = "scope:unassigned";
      state.coordination.owner_evidence.acceptance_binding.shared_resource_ref = "private:foreign-resource";
    } else state.coordination.owner_evidence.expires_at = "invalid-date";
    await openActivationIntent(page);
    await page.getByRole("textbox", { name: "Saved shared-resource review reference", exact: true }).fill("coordination-review:controlled");
    await page.getByRole("button", { name: "Load saved review", exact: true }).click();
    await expect.poll(() => state.calls.some(item => item.path.includes("/coordination/reviews/"))).toBe(true);
    await expect(page.getByRole("button", { name: "Load saved review", exact: true })).toBeEnabled();
    await expect(page.getByRole("button", { name: "Prepare read-only plan", exact: true })).toBeDisabled();
    await expect(page.getByText("Review selected", { exact: true })).toHaveCount(0);
    if (condition === "expired") await expect(page.getByText("Review expired", { exact: true })).toBeVisible();
    else await expect(page.getByText("private:foreign-resource", { exact: true })).toHaveCount(0);
    expect(state.calls.filter(item => item.method !== "GET")).toEqual([]);
    expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
  });
}

for (const status of [403, 503]) test(`Unavailable shared-resource read (${status}) never falls back to planning or reveals server details`, async ({ page }) => {
  const state = await fixture(page, "operator");
  await page.route("**/coordination/reviews/**", route => route.fulfill({
    status, json: { detail: "Do not disclose private owner or legacy operation contents." },
  }));
  await openActivationIntent(page);
  await page.getByRole("textbox", { name: "Saved shared-resource review reference", exact: true }).fill("coordination-review:denied");
  await page.getByRole("button", { name: "Load saved review", exact: true }).click();
  await expect(page.getByText(/This review is unavailable with your current access/)).toBeVisible();
  await expect(page.getByText("Do not disclose private owner or legacy operation contents.", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Prepare read-only plan", exact: true })).toBeDisabled();
  expect(state.calls.filter(item => item.method !== "GET")).toEqual([]);
  expect(state.errors).toEqual([]);
});

test("A selected shared-resource review stops enabling planning when it expires on screen", async ({ page }) => {
  const state = await fixture(page, "operator");
  await openActivationIntent(page);
  await page.getByRole("textbox", { name: "Saved shared-resource review reference", exact: true }).fill("coordination-review:controlled");
  await page.getByRole("button", { name: "Load saved review", exact: true }).click();
  await expect(page.getByText("Review selected", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Prepare read-only plan", exact: true })).toBeEnabled();
  await page.clock.install();
  await page.clock.fastForward(301_000);
  await expect(page.getByText("Review expired", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Prepare read-only plan", exact: true })).toBeDisabled();
  expect(state.calls.filter(item => item.method !== "GET")).toEqual([]);
  expect(state.errors).toEqual([]);
});

test("Read-only observer can inspect a saved review but cannot prepare or authorize a plan", async ({ page }) => {
  const state = await fixture(page, "observer");
  await page.goto("/onboarding");
  await expect(page.getByRole("heading", { name: "Admission and inherited controls", exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "3 · Review and apply", exact: true }).click();
  await choose(page, "Onboarding plan purpose", "activation");
  await page.getByRole("textbox", { name: "Saved shared-resource review reference", exact: true }).fill("coordination-review:controlled");
  await page.getByRole("button", { name: "Load saved review", exact: true }).click();
  await expect(page.getByText("Review selected", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Prepare read-only plan", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Approve exact digest", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Apply approved plan", exact: true })).toHaveCount(0);
  expect(state.calls.filter(item => item.method !== "GET")).toEqual([]);
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
});

test("Changing application clears the saved review and ignores its delayed response", async ({ page }) => {
  const state = await fixture(page, "operator", { secondWorkspace: true });
  let entered = false, release!: () => void;
  const blocked = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/coordination/reviews/**", async route => {
    entered = true; await blocked;
    await route.fulfill({ json: state.coordination });
  });
  await openActivationIntent(page);
  await page.getByRole("textbox", { name: "Saved shared-resource review reference", exact: true }).fill("coordination-review:controlled");
  await page.getByRole("button", { name: "Load saved review", exact: true }).click();
  await expect.poll(() => entered).toBe(true);
  await choose(page, "Authorized scope", "Second controlled application");
  release();
  await expect(page.getByText("baseline:second-platform", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "3 · Review and apply", exact: true }).click();
  await choose(page, "Onboarding plan purpose", "activation");
  await expect(page.getByRole("textbox", { name: "Saved shared-resource review reference", exact: true })).toHaveValue("");
  await expect(page.getByText("shared-resource:controlled", { exact: true })).toHaveCount(0);
  await expect(page.getByText("Review selected", { exact: true })).toHaveCount(0);
  expect(state.calls.filter(item => item.method !== "GET")).toEqual([]);
  expect(state.errors).toEqual([]);
});

test("Organization-only allocator can onboard without an existing workspace; payload contains only permitted intent", async ({ page }) => {
  const state = await fixture(page, "allocator");
  await page.goto("/onboarding");
  await expect(page.getByRole("heading", { name: "Application onboarding", exact: true })).toBeVisible();
  await choose(page, "Allocation policy", "policy:controlled");
  await page.getByRole("textbox", { name: "Application name", exact: true }).fill("Controlled application");
  await page.getByRole("textbox", { name: "Use case reference", exact: true }).fill("use-case:controlled");
  await choose(page, "Owner", "owner:controlled");
  await choose(page, "Source repository", "repository:controlled");
  await choose(page, "Data classification", "classification:synthetic");
  await page.getByRole("button", { name: "Allocate application", exact: true }).click();
  await expect(page.getByText(/Admission remains quarantined/)).toBeVisible();
  const mutation = state.calls.find(call => call.method === "POST")!;
  expect(mutation.body).toEqual({ schema_version: "aigp.onboarding.v1", expected_revision: 0, payload: {
    organisation_ref: org, display_name: "Controlled application", use_case_ref: "use-case:controlled",
    owner_ref: "owner:controlled", source_repository_ref: "repository:controlled",
    security_domain_ref: "security-domain:controlled", data_classification_ref: "classification:synthetic",
    environment_refs: [env], allocation_policy_refs: ["policy:controlled"],
  } });
  expect(mutation.key).toBeTruthy();
  expect(state.calls.some(call => call.path.includes("/environments/"))).toBe(false);
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
});

test("Builder edits exact draft, validates source, prepares plan but cannot approve or apply", async ({ page }) => {
  const state = await fixture(page, "builder");
  await page.goto("/onboarding"); await openSavedDraft(page);
  await page.getByRole("textbox", { name: "Source revision", exact: true }).fill("source:updated");
  await page.getByRole("textbox", { name: "Owner configuration draft references", exact: true }).fill("configuration-draft:one\nconfiguration-draft:two");
  await page.getByRole("textbox", { name: "Requested shared services", exact: true }).fill("service:gateway\nservice:registry");
  await page.getByRole("button", { name: "Apply draft changes", exact: true }).click();
  await expect.poll(() => state.calls.some(call => call.method === "PATCH")).toBe(true);
  const saved = state.calls.find(call => call.method === "PATCH")!;
  expect(saved.body.expected_revision).toBe(1); expect(saved.body.subject_ref).toBe("draft:controlled");
  expect(saved.body.payload.owner_configuration_draft_refs).toEqual(["configuration-draft:one", "configuration-draft:two"]);
  expect(saved.body.payload.requested_service_refs).toEqual(["service:gateway", "service:registry"]);
  expect(saved.key).toBeTruthy();
  await page.getByRole("tab", { name: "2 · Validate", exact: true }).click();
  await page.getByRole("textbox", { name: "Source attestation reference", exact: true }).fill("attestation:controlled");
  await page.getByRole("button", { name: "Compile and validate", exact: true }).click();
  await expect(page.getByText(/Immutable snapshot created/)).toBeVisible();
  const validation = state.calls.find(call => call.path.endsWith("/validate"))!;
  expect(validation.body).toMatchObject({ expected_revision: 2, subject_ref: "draft:controlled", payload: { source_attestation_ref: "attestation:controlled" } });
  await page.getByRole("tab", { name: "3 · Review and apply", exact: true }).click();
  await page.getByRole("button", { name: "Prepare read-only plan", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Exact plan", exact: true })).toBeVisible();
  expect(state.calls.find(call => call.path.endsWith("/plans"))!.body).toMatchObject({
    expected_revision: 0, payload: { purpose: "registration", subject: { kind: "effective-binding-snapshot", snapshot_ref: "snapshot:controlled", snapshot_digest: digest }, allow_removals: false, allow_replacements: false },
  });
  await expect(page.getByRole("button", { name: "Approve exact digest", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Apply approved plan", exact: true })).toHaveCount(0);
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
});

test("Operator decisions fence the status subject and exact digest; uncertain execution is read-reconciled", async ({ page }) => {
  const state = await fixture(page, "operator");
  await page.goto("/onboarding");
  await expect(page.getByRole("heading", { name: "Admission and inherited controls", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Save draft", exact: true })).toHaveCount(0);
  await page.getByRole("tab", { name: "3 · Review and apply", exact: true }).click();
  await page.getByRole("textbox", { name: "Reviewed subject and plan intent", exact: true }).fill(JSON.stringify({
    purpose: "registration", subject: { kind: "effective-binding-snapshot", snapshot_ref: "snapshot:controlled", snapshot_digest: digest },
    allow_removals: false, allow_replacements: false,
  }));
  await page.getByRole("button", { name: "Prepare read-only plan", exact: true }).click();
  await page.getByRole("textbox", { name: "Approval reason code", exact: true }).fill("controlled_review");
  await page.getByRole("button", { name: "Approve exact digest", exact: true }).click();
  await expect(page.getByRole("button", { name: "Apply approved plan", exact: true })).toBeEnabled();
  const decision = state.calls.find(call => call.path.endsWith("/approval"))!;
  expect(decision.body).toMatchObject({ expected_revision: 1, subject_ref: "plan-status:controlled", payload: { plan_digest: digest, decision: "approve", reason_code: "controlled_review" } });
  await page.getByRole("button", { name: "Apply approved plan", exact: true }).click();
  await page.getByRole("tab", { name: "4 · Operations", exact: true }).click();
  await expect(page.getByRole("button", { name: "Reconcile through read-back", exact: true })).toBeVisible();
  expect(state.calls.find(call => call.path.endsWith("/apply"))!.body).toMatchObject({
    expected_revision: 2, subject_ref: "plan-status:controlled", payload: { plan_digest: digest, approval_ref: "approval:controlled" },
  });
  await page.getByRole("button", { name: "Reconcile through read-back", exact: true }).click();
  await expect.poll(() => state.calls.some(call => call.path.endsWith("/reconcile"))).toBe(true);
  expect(state.calls.find(call => call.path.endsWith("/reconcile"))!.body).toMatchObject({
    expected_revision: 4, subject_ref: "operation:controlled", payload: { mode: "read_back_only" },
  });
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
});

test("Temporal observer progresses through exact bindings, separates grants and does not infer health", async ({ page }) => {
  const state = await fixture(page, "observer");
  await page.goto("/temporal");
  await expect(page.getByText("not connected", { exact: true }).first()).toBeVisible();
  await page.getByRole("button", { name: "Controlled Temporal", exact: true }).click();
  await choose(page, "Allocated Temporal namespace", "controlled-app");
  await expect(page.getByText("controlled-queue", { exact: true })).toBeVisible();
  await expect(page.getByText("partial", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Workers and versions", exact: true }).click();
  await expect(page.getByText("compute:controlled", { exact: true })).toBeVisible();
  await expect(page.getByText("build:obsolete", { exact: true })).toHaveCount(0);
  await expect(page.getByText("Stale", { exact: true }).filter({ visible: true }).first()).toBeVisible();
  await page.getByRole("tab", { name: "Exact workflow runs", exact: true }).click();
  await page.getByRole("button", { name: "workflow:controlled", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Execution details", exact: true })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Redacted history", exact: true })).toHaveCount(0);
  await expect(page.getByRole("tab", { name: "Safe application metadata", exact: true })).toHaveCount(0);
  await expect(page.getByRole("tab", { name: "Observability", exact: true })).toHaveCount(0);
  expect(state.calls.some(call => /\/(history|metadata|links)$/.test(call.path))).toBe(false);
  for (const call of state.calls.filter(call => call.path.startsWith("/v1/operations/temporal/"))) {
    expect(call.url.searchParams.get("application_ref")).toBe(app);
    expect(call.url.searchParams.get("environment")).toBe(env);
  }
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
});

test("Available Temporal server observations never imply an unrecorded SDK or UI version", async ({ page }) => {
  const state = await fixture(page, "observer");
  const now = new Date().toISOString(), expires = new Date(Date.now() + 300_000).toISOString();
  await page.route("**/v1/operations/temporal/services?**", route => route.fulfill({ json: [{
    service_binding_ref: "temporal-service:version-check", owner_ref: "owner:platform",
    ownership: "shared", provider_label: "Version observation", namespaces: [],
    connection: { value: "reachable", observation: { availability: "available", source_ref: "source:server", observed_at: now, expires_at: expires } },
    observed_versions: { value: { server: "1.32.0", sdk: null, ui: null },
      observation: { availability: "available", source_ref: "source:server", observed_at: now, expires_at: expires } },
  }] }));
  await page.goto("/temporal");
  await page.getByRole("button", { name: "Version observation", exact: true }).click();
  await page.getByRole("button", { name: "Observed versions and provenance", exact: true }).click();
  await expect(page.getByText("1.32.0", { exact: true })).toBeVisible();
  await expect(page.getByText("No version recorded", { exact: true })).toHaveCount(2);
  await expect(page.getByText("available", { exact: true })).toHaveCount(0);
  await expect(page.getByText("source:server", { exact: true })).toBeVisible();
  expect(state.errors).toEqual([]);
  expect(state.calls.every(call => call.method === "GET")).toBe(true);
});

test("Temporal history and links use independently granted exact-run APIs and bound pagination", async ({ page }) => {
  const state = await fixture(page, "observer", { fullReads: true });
  await page.goto("/temporal");
  await page.getByRole("button", { name: "Controlled Temporal", exact: true }).click();
  await choose(page, "Allocated Temporal namespace", "controlled-app");
  await page.getByRole("tab", { name: "Exact workflow runs", exact: true }).click();
  await page.getByRole("button", { name: "workflow:controlled", exact: true }).click();
  await page.getByRole("tab", { name: "Redacted history", exact: true }).click();
  await expect(page.getByText("WORKFLOW_EXECUTION_STARTED", { exact: true })).toBeVisible();
  const next = page.getByRole("button", { name: "Next page", exact: true }).last();
  await expect(next).toBeEnabled(); await next.click();
  await expect.poll(() => state.calls.some(call => call.path.endsWith("/history") && call.url.searchParams.get("cursor") === "cursor:controlled-history-page")).toBe(true);
  await page.getByRole("tab", { name: "Safe application metadata", exact: true }).click();
  await expect(page.getByText("Controlled safe metadata", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Observability", exact: true }).click();
  await expect(page.getByText(/SOURCE_NOT_CONNECTED/).last()).toBeVisible();
  await expect(page.getByRole("button", { name: "Open workspace", exact: true })).toHaveCount(0);
  expect(state.calls.some(call => call.path.endsWith("/executions/execution:controlled/history"))).toBe(true);
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
});

test("No selected scope or unconfigured Temporal allocation remains explicit and makes no arbitrary provider requests", async ({ page }) => {
  const state = await fixture(page, "observer", { noServices: true });
  await page.goto("/temporal");
  await expect(page.getByText(/No Temporal service is allocated/)).toBeVisible();
  expect(state.calls.filter(call => call.path.startsWith("/v1/operations/temporal/")).map(call => call.path))
    .toEqual(["/v1/operations/temporal/services"]);
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
  const accessibility = await new AxeBuilder({ page }).disableRules(["color-contrast"]).analyze();
  expect(accessibility.violations.filter(item => item.impact === "critical" || item.impact === "serious")).toEqual([]);
});

test("Scoped assistant on onboarding remains advisory and sends the current canonical context", async ({ page }) => {
  const state = await fixture(page, "builder");
  await page.goto("/onboarding");
  await page.getByRole("button", { name: "AIGP assistant", exact: true }).click();
  await page.getByRole("textbox", { name: "What would you like to set up?", exact: true }).fill("Explain missing configuration and evidence.");
  await page.getByRole("button", { name: "Ask assistant", exact: true }).click();
  await expect(page.getByText("Controlled scoped guidance only.", { exact: true })).toBeVisible();
  expect(state.calls.find(call => call.path === "/v1/assistant/proposals")!.body).toMatchObject({
    section: "onboarding", application_ref: app, environment: env, message: "Explain missing configuration and evidence.",
  });
  await expect(page.getByRole("button", { name: /^Review in/ })).toHaveCount(0);
  expect(state.calls.filter(call => call.method !== "GET").map(call => call.path)).toEqual(["/v1/assistant/proposals"]);
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
});

test("Allocated workspace keeps composite authority and explicitly granted Temporal environment; URLs use canonical coordinates", async ({ page }) => {
  const state = await fixture(page, "observer", { allocatedScope: true, noServices: true });
  await page.goto("/onboarding");
  await expect(page.getByRole("heading", { name: "Admission and inherited controls", exact: true })).toBeVisible();
  await page.goto("/temporal");
  await expect(page.getByText(/No Temporal service is allocated/)).toBeVisible();
  expect(state.calls.some(call => call.path === decodeURIComponent(prefix))).toBe(true);
  const temporal = state.calls.find(call => call.path === "/v1/operations/temporal/services")!;
  expect(temporal.url.searchParams.get("application_ref")).toBe(app);
  expect(temporal.url.searchParams.get("environment")).toBe(env);
  expect(state.calls.some(call => call.path.includes("/applications/onboarding-scope:"))).toBe(false);
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
});

test("Allocated Temporal access cannot borrow an ungranted canonical environment", async ({ page }) => {
  const state = await fixture(page, "observer", { allocatedScope: true, temporalEnvironmentGrant: false });
  await page.goto("/temporal");
  await expect(page.getByRole("heading", { name: "Access restricted", exact: true })).toBeVisible();
  expect(state.calls.some(call => call.path.startsWith("/v1/operations/temporal/"))).toBe(false);
});

test("A workspace without scopes never queries arbitrary application or Temporal bindings", async ({ page }) => {
  const state = await fixture(page, "observer", { noScopes: true });
  await page.goto("/temporal");
  await expect(page.getByText(/No authorized scopes are assigned/)).toBeVisible();
  expect(state.calls.some(call => call.path.startsWith("/v1/operations/temporal/"))).toBe(false);
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
});

test("Temporal assistant never promotes workflow suggestions into application decisions", async ({ page }) => {
  const state = await fixture(page, "observer", { noServices: true });
  await page.goto("/temporal");
  await expect(page.getByText(/No Temporal service is allocated/)).toBeVisible();
  await page.getByRole("button", { name: "AIGP assistant", exact: true }).click();
  await page.getByRole("textbox", { name: "What would you like to set up?", exact: true }).fill("Explain missing exact-run observations.");
  await page.getByRole("button", { name: "Ask assistant", exact: true }).click();
  await expect(page.getByText("Controlled scoped guidance only.", { exact: true })).toBeVisible();
  expect(state.calls.find(call => call.path === "/v1/assistant/proposals")!.body).toMatchObject({
    section: "temporal", application_ref: app, environment: env,
  });
  await expect(page.getByRole("button", { name: /^Review in/ })).toHaveCount(0);
  expect(state.calls.filter(call => call.method !== "GET").map(call => call.path)).toEqual(["/v1/assistant/proposals"]);
});

test("Changing workspace clears selected draft and ignores an earlier delayed scoped read", async ({ page }) => {
  const state = await fixture(page, "builder", { secondWorkspace: true });
  await page.goto("/onboarding");
  await expect(page.getByRole("textbox", { name: "SDK release", exact: true })).toHaveValue("");
  await expect(page.getByRole("button", { name: "Save draft", exact: true })).toBeDisabled();
  await openSavedDraft(page);
  await expect(page.getByRole("textbox", { name: "Source revision", exact: true })).toHaveValue("source:controlled");
  await expect(page.getByRole("textbox", { name: "SDK release", exact: true })).toHaveValue("release:aigp@0.3.0");
  await page.getByRole("textbox", { name: "SDK release", exact: true }).fill("");
  await expect(page.getByRole("button", { name: "Apply draft changes", exact: true })).toBeDisabled();
  await page.getByRole("textbox", { name: "SDK release", exact: true }).fill("release:aigp@0.3.0");
  await expect(page.getByRole("button", { name: "Apply draft changes", exact: true })).toBeEnabled();
  let release!: () => void;
  const blocked = new Promise<void>(resolve => { release = resolve; });
  let entered = false;
  await page.route("**/v1/onboarding/applications/application%3Acontrolled/environments/environment%3Acontrolled/drafts", async route => {
    entered = true; await blocked;
    await route.fulfill({ json: { items: [], next_cursor: null } });
  });
  await choose(page, "Authorized scope", "Second controlled application");
  await expect(page.getByText("baseline:second-platform", { exact: true })).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Source revision", exact: true })).toHaveValue("");
  await expect(page.getByRole("textbox", { name: "SDK release", exact: true })).toHaveValue("");
  await expect(page.getByText("admission:controlled", { exact: true })).toHaveCount(0);
  await choose(page, "Authorized scope", "Controlled application");
  await expect.poll(() => entered).toBe(true);
  await choose(page, "Authorized scope", "Second controlled application");
  release();
  await expect(page.getByText("baseline:second-platform", { exact: true })).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Source revision", exact: true })).toHaveValue("");
  await expect(page.getByRole("textbox", { name: "SDK release", exact: true })).toHaveValue("");
  expect(state.calls.filter(call => call.method !== "GET")).toEqual([]);
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
});
