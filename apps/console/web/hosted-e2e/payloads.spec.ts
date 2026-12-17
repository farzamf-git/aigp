import { expect, type BrowserContext, type Page } from "@playwright/test";
import { api, login, test } from "./helpers";
import { readFileSync } from "node:fs";

function wrongShapes(value: any, path: (string | number)[] = []): { path: (string | number)[]; invalid: unknown }[] {
  if (value && typeof value === "object") {
    const entries = Array.isArray(value) ? value.slice(0, 1).map((item, index) => [index, item] as const) : Object.entries(value);
    return entries.flatMap(([key, child]) => [
      { path: [...path, key], invalid: child && typeof child === "object" && !Array.isArray(child) ? [] : {} },
      ...wrongShapes(child, [...path, key]),
    ]);
  }
  return [];
}
test("live nested input contracts reject wrong shapes and unknown fields without changing system or starting jobs", async ({ page, browser }) => {
  await login(page, undefined, true, "/control");
  const contexts: BrowserContext[] = [];
  async function rolePage(variable: string, path: string) {
    const context = await browser.newContext({ baseURL: process.env.AIGP_CONSOLE_URL });
    contexts.push(context);
    const role = await context.newPage();
    await login(role, JSON.parse(readFileSync(process.env[variable]!, "utf8")), true, path);
    return role;
  }
  const builder = await rolePage("AIGP_CONSOLE_BUILDER_CREDENTIALS_FILE", "/build");
  const operator = await rolePage("AIGP_CONSOLE_OPERATOR_CREDENTIALS_FILE", "/execute");
  try {
  const system = (await api(builder, "/v1/build/systems")).body[0];
  const profile = (await api(page, "/v1/control/profiles?scope_ref=application%3Areference")).body
    .sort((a: any, b: any) => b.version - a.version)[0];
  const created = await api(page, "/v1/control/drafts", "POST", { ...profile, version: profile.version + 1 });
  expect(created.status).toBe(201);
  const draft = created.body;
  const candidate = (await api(operator, "/v1/execute/candidates")).body[0];
  const target = (await api(operator, "/v1/execute/targets")).body[0];
  const review = (await api(operator, "/v1/execute/deployment-reviews")).body.find((item: any) => item.plan_digest);
  expect(candidate).toBeTruthy();
  expect(review).toBeTruthy();
  const base = `/v1/build/systems/${encodeURIComponent(system.system_ref)}`;
  const decision = `/v1/execute/deployment-reviews/${encodeURIComponent(review.review_ref)}`;
  const governance = (await api(page, "/v1/enterprise/governance?application_ref=application%3Areference")).body;
  const retention = (await api(page, "/v1/enterprise/retention")).body;
  const setupView = (await api(builder, base + "/setup")).body;
  const setup = setupView.setup;
  const setupUpdate = {
    expected_version: setup?.version ?? 0, use_case: setup?.use_case ?? "Schema acceptance",
    owner_ref: setup?.owner_ref ?? "owner:acceptance",
    runtime_ref: setup?.runtime_ref ?? setupView.choices.runtime_refs[0],
    sdk_ref: setup?.sdk_ref ?? setupView.choices.sdk_refs[0],
    orchestration_ref: setup?.orchestration_ref ?? setupView.choices.orchestration_refs[0],
    identity_ref: setup?.identity_ref ?? setupView.choices.identity_refs[0],
    budget_profile_ref: setup?.budget_profile_ref ?? null,
    required_gate_refs: setup?.required_gate_refs ?? setupView.mandatory_gate_refs,
    evaluation_profile_refs: setup?.evaluation_profile_refs ?? setupView.mandatory_evaluation_profile_refs,
  };
  const nomination = (await api(operator, "/v1/execute/nominations")).body.find((item: any) => item.state === "nominated");
  expect(nomination).toBeTruthy();
  const cases: [Page, string, string, any][] = [
    [page, "POST", "/v1/control/drafts", draft.manifest],
    [page, "PATCH", `/v1/control/drafts/${encodeURIComponent(draft.draft_ref)}`, { manifest: draft.manifest, expected_revision: draft.revision }],
    [page, "POST", `/v1/control/drafts/${encodeURIComponent(draft.draft_ref)}/activate`, { expected_digest: draft.effective_digest }],
    [page, "POST", `/v1/control/profiles/${encodeURIComponent(review.control_profile_ref ?? profile.profile_id + "@" + profile.version)}/rollback`, { scope_ref: profile.scope_ref }],
    [builder, "POST", "/v1/build/systems", system],
    [builder, "POST", base + "/bind-control", { profile_ref: system.control_profile_ref }],
    [builder, "POST", base + "/test", { mode: "local" }],
    [builder, "POST", base + "/ci-runs", { source_provider_ref: "repository" }],
    [operator, "POST", "/v1/execute/deployment-reviews", { candidate_ref: candidate.candidate_ref, target_ref: target.target_ref }],
    [operator, "POST", decision + "/approval", { expected_plan_digest: review.plan_digest }],
    [operator, "POST", decision + "/execute", { expected_plan_digest: review.plan_digest }],
    [operator, "POST", "/v1/execute/promotions", { candidate_ref: candidate.candidate_ref, environment: target.environment }],
    [operator, "POST", "/v1/execute/resilience/overrides", { target_ref: target.target_ref, routing_scope: profile.scope_ref,
      action: "disable", reason_code: "SCHEMA_AUDIT", expires_at: new Date(Date.now() + 300_000).toISOString(), expected_version: 1 }],
    [page, "PUT", "/v1/enterprise/governance", { application_ref: governance.application_ref, expected_version: governance.version, controls: governance.controls }],
    [builder, "POST", "/v1/build/nominations", { candidate_ref: candidate.candidate_ref, target_ref: target.target_ref }],
    [page, "POST", "/v1/enterprise/retention", { preview_digest: retention.preview_digest }],
    [builder, "PUT", base + "/setup", setupUpdate],
    [page, "POST", "/v1/assistant/proposals", { section: "control", application_ref: system.application_ref,
      environment: system.environment, control_mode: "enterprise", message: "Inspect current controls." }],
    [operator, "POST", "/v1/operations/hitl/review%3Aschema-absent/decisions",
      { expected_digest: "sha256:" + "a".repeat(64), decision: "approve", reason: "Schema acceptance" }],
    [operator, "POST", `/v1/execute/nominations/${encodeURIComponent(nomination.nomination_ref)}/retire`,
      { expected_nominated_at: nomination.nominated_at, expected_governance_digest: nomination.governance_digest,
        reason: "Schema acceptance" }],
  ];
  const beforeJobs = (await api(builder, "/v1/jobs")).body.map((job: any) => job.job_ref).sort();
  const ci = (await api(builder, "/v1/jobs")).body.find((job: any) => job.kind === "ci" && job.state === "succeeded");
  expect(ci).toBeTruthy();
  const readPaths: [Page, string][] = [
    [page, "/v1/session"], [page, "/v1/scopes"], [page, "/v1/releases"],
    [page, "/v1/control/profiles"], [page, `/v1/control/profiles/${encodeURIComponent(profile.profile_id + "@" + profile.version)}`],
    [page, `/v1/control/activation?scope_ref=${encodeURIComponent(profile.scope_ref)}`],
    [page, `/v1/control/events?scope_ref=${encodeURIComponent(profile.scope_ref)}`],
    [page, `/v1/control/drafts/${encodeURIComponent(draft.draft_ref)}/effective`],
    [page, "/v1/enterprise/governance?application_ref=application%3Areference"], [page, "/v1/enterprise/retention"],
    [builder, "/v1/build/systems"], [builder, base], [builder, base + "/setup"], [builder, "/v1/build/candidates"],
    [builder, `/v1/build/candidates/${encodeURIComponent(candidate.candidate_ref)}`],
    [builder, `/v1/build/ci-runs/${encodeURIComponent(ci.job_ref)}`],
    [builder, "/v1/build/targets"], [builder, "/v1/build/nominations"],
    [operator, "/v1/execute/candidates"], [operator, `/v1/execute/candidates/${encodeURIComponent(candidate.candidate_ref)}`],
    [operator, "/v1/execute/targets"], [operator, "/v1/execute/deployment-reviews"], [operator, "/v1/execute/nominations"],
    [operator, "/v1/execute/fleet"], [operator, "/v1/releases/agents"], [operator, "/v1/execute/promotions"],
    [operator, `/v1/execute/live?scope_ref=${encodeURIComponent(target.environment)}`],
    [operator, `/v1/execute/health?scope_ref=${encodeURIComponent(target.environment)}`],
    [operator, `/v1/execute/reviews?scope_ref=${encodeURIComponent(target.environment)}`],
    [builder, `/v1/execute/evidence?journey_ref=${encodeURIComponent(ci.journey_ref)}`],
    [builder, "/v1/jobs"], [builder, `/v1/jobs/${encodeURIComponent(ci.job_ref)}`],
    [builder, `/v1/jobs/${encodeURIComponent(ci.job_ref)}/events?after_sequence=1`],
    [builder, `/v1/jobs/${encodeURIComponent(ci.job_ref)}/stream`],
    [operator, "/v1/operations/dashboard?application_ref=application%3Areference&environment=environment%3Areference"],
    [operator, "/v1/operations/hitl?application_ref=application%3Areference&environment=environment%3Areference"],
  ];
  for (const [role, path] of readPaths) {
    const response = await api(role, path);
    expect(response.status, path).toBe(200);
    expect(response.cache_control, path).toContain("no-store");
    if (path.endsWith("/stream")) expect(response.body).toContain("data:");
  }
  const absentPromotion = await api(operator, "/v1/execute/promotions/promotion%3Aaudit-absent");
  expect(absentPromotion.status).toBe(404);
  for (const suffix of ["simulate", "impact"]) {
    expect((await api(page, `/v1/control/drafts/${encodeURIComponent(draft.draft_ref)}/${suffix}`, "POST")).status).toBe(200);
  }
  expect((await api(builder, base + "/validate", "POST")).status).toBe(200);
  for (const [role, method, path, body] of cases) {
    for (const probe of wrongShapes(body)) {
      const payload = structuredClone(body);
      let cursor = payload;
      for (const key of probe.path.slice(0, -1)) cursor = cursor[key];
      cursor[probe.path.at(-1)!] = probe.invalid;
      const response = await api(role, path, method, payload);
      expect(response.status, `${method} ${path} ${probe.path.join(".")}`).toBe(422);
      expect(Array.isArray(response.body.detail), `Schema rejection for ${probe.path.join(".")}`).toBe(true);
      expect(response.body.detail.some((item: any) => {
        const location = item.loc?.slice(1) ?? [];
        return probe.path.every((key, index) => location[index] === key);
      }), `Rejection must identify the edited field ${probe.path.join(".")}`).toBe(true);
    }
    const unknown = await api(role, path, method, { ...body, _audit_unknown_field: true });
    expect(unknown.status).toBe(422);
    expect(unknown.body.detail.some((item: any) => item.type === "extra_forbidden")).toBe(true);
  }
  expect((await api(builder, base)).body).toEqual(system);
  expect((await api(builder, base + "/setup")).body).toEqual(setupView);
  expect((await api(page, `/v1/control/drafts/${encodeURIComponent(draft.draft_ref)}/effective`)).body).toEqual(draft);
  expect((await api(builder, "/v1/jobs")).body.map((job: any) => job.job_ref).sort()).toEqual(beforeJobs);
  expect((await api(builder, base + "/test", "POST", { mode: "sandbox" })).status).toBe(422);
  const validation = await api(builder, base + "/test", "POST", {});
  expect(validation.status).toBe(200);
  expect(validation.body.kind).toBe("build-validation");
  const evidence = await api(builder, `/v1/execute/evidence?journey_ref=${encodeURIComponent(validation.body.journey_ref)}`);
  expect(evidence.status).toBe(200);
  expect(evidence.body.map((item: any) => item.evidence_ref)).toEqual(validation.body.evidence_refs);
  expect(evidence.body[0].attributes.valid).toBe(true);
  expect((await api(page, "/v1/enterprise/governance?application_ref=application%3Areference")).body).toEqual(governance);
  } finally { await Promise.all(contexts.map(context => context.close())); }
});
