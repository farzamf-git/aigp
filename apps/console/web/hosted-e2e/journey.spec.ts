// Hosted e2e: the persona journeys on the live Console, and refusals for super-user and scoped Execute mutations.
import { expect, type BrowserContext, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { resolve } from "node:path";

import { test, login, api, check, chooseOption, releaseVersion } from "./helpers";
async function poll(page: Page, path: string, select: (body: any) => any, success: string) {
  let value: any;
  await expect.poll(async () => {
    const response = await api(page, path);
    expect(response.status).toBe(200);
    value = select(response.body);
    if (value?.state === "failed") throw new Error(value.failure ?? value.terminal_outcome ?? "Worker failed");
    return value?.state;
  }, { timeout: 600_000, intervals: [2000, 5000] }).toBe(success);
  return value;
}
// Compose, Bind, Validate and Submit to CI as the Builder; returns the signed candidate of that exact CI run.
async function submitCandidate(builder: Page) {
  await builder.goto("/build");
  await builder.getByRole("button", { name: "Compose", exact: true }).click();
  await builder.getByRole("button", { name: "Bind active controls", exact: true }).click();
  await expect(builder.getByText("System bound to the active Control profile.", { exact: true })).toBeVisible();
  await builder.getByRole("button", { name: "Review bundle", exact: true }).click();
  const editor = builder.getByRole("textbox", { name: "System manifest" });
  await expect(editor).toHaveValue(/^\s*\{/);
  const edited = JSON.parse(await editor.inputValue()); edited.version += 1;
  await editor.fill(JSON.stringify(edited, null, 2));
  await builder.getByRole("button", { name: "Save manifest", exact: true }).click();
  await expect(builder.getByText("System manifest saved.", { exact: true })).toBeVisible();
  const system = (await api(builder, "/v1/build/systems")).body[0];
  expect(system.version).toBe(edited.version);
  await builder.getByRole("button", { name: "Use case and delivery", exact: true }).click();
  await builder.getByRole("textbox", { name: "Use case", exact: true }).fill("Governed reference delivery acceptance");
  const builderSubject = (await api(builder, "/v1/session")).body.subject;
  await builder.getByRole("textbox", { name: "Accountable owner", exact: true }).fill(builderSubject);
  await builder.getByRole("button", { name: "Apply delivery setup", exact: true }).click();
  await expect(builder.getByText("Delivery setup applied.", { exact: false })).toBeVisible();
  const deliverySetup = (await api(builder, `/v1/build/systems/${encodeURIComponent(system.system_ref)}/setup`)).body.setup;
  expect(deliverySetup.digest).toMatch(/^sha256:[0-9a-f]{64}$/);
  expect(deliverySetup.required_gate_refs.length).toBeGreaterThan(0);
  await builder.getByRole("button", { name: "CI and evaluations", exact: true }).click();
  await builder.getByRole("button", { name: "Validate system", exact: true }).click();
  await expect(builder.getByText("System validation passed.", { exact: false })).toBeVisible();
  const priorJobs = new Set((await api(builder, "/v1/jobs")).body.map((item: any) => item.job_ref));
  await builder.getByRole("button", { name: "Submit to CI", exact: true }).click();
  await expect(builder.getByRole("heading", { name: "CI run", exact: true })).toBeVisible();
  const ci = await poll(builder, "/v1/jobs", jobs => jobs.find((item: any) => item.kind === "ci" && !priorJobs.has(item.job_ref)), "succeeded");
  const candidate = (await api(builder, "/v1/build/candidates")).body.find((item: any) => item.system_ref === system.system_ref && item.evidence_refs.some((ref: string) => ci.evidence_refs.includes(ref)));
  return { system, edited, deliverySetup, builderSubject, ci, candidate };
}
// The Builder submits the candidate's release and the Controller accepts and approves it: nomination answers 409
// until Control approves the release (enterprise.nominate, CTL-4). POST /v1/control/releases needs the hook-up
// request's kit digest and first-stage registry records.
async function approveRelease(builder: Page, controller: Page, candidate: any) {
  const requestFile = process.env.AIGP_CONSOLE_HOOKUP_REQUEST_FILE;
  if (!requestFile) throw new Error("The release journey needs AIGP_CONSOLE_HOOKUP_REQUEST_FILE: the newest prepared "
    + "hook-up request (the live-state register's hookup_attempts.<ref>.request).");
  const hookup = JSON.parse(readFileSync(requestFile, "utf8"));
  const kitDigest = execFileSync(resolve("../../../.venv/bin/python"), ["-c", "import base64, json, sys; "
    + "from agentic_harness_delivery.deployment.hookup_kit import HookupKit; "
    + "envelope = json.loads(base64.b64decode(json.load(open(sys.argv[1]))['kit_envelope'])); "
    + "print(HookupKit.model_validate_json(base64.b64decode(envelope['payload'])).digest)", requestFile],
    { encoding: "utf8" }).trim();
  // shortcut: nothing emits aigp.conformance-report.v1 yet and the Console stores this digest unverified, so the
  // journey pins the candidate's CI gate outcomes; use the report's digest once Build produces one.
  const conformance = candidate.conformance_report_digest
    ?? `sha256:${createHash("sha256").update(JSON.stringify(candidate.gate_outcomes)).digest("hex")}`;
  const submitted = await api(builder, "/v1/control/releases", "POST", { candidate_ref: candidate.candidate_ref,
    kit_digest: kitDigest, conformance_report_digest: conformance, control_scope_ref: "application:reference",
    stage: hookup.stage, registry_record_ids: hookup.inputs.registry_record_ids });
  expect(submitted.status, JSON.stringify(submitted.body)).toBe(201);
  await controller.goto("/controller/reviews");
  await expect(controller.getByRole("heading", { name: "Candidate reviews", exact: true, level: 1 })).toBeVisible();
  const scope = "application%3Areference";
  const release = (await api(controller, `/v1/control/releases?scope_ref=${scope}`)).body
    .find((item: any) => item.release_ref === submitted.body.release_ref);
  expect(release.evidence).toBe("pending");
  const row = controller.getByRole("row").filter({ hasText: release.release_ref });
  await row.getByRole("button", { name: "Accept", exact: true }).click();
  await expect.poll(async () => (await api(controller, `/v1/control/releases?scope_ref=${scope}`)).body
    .find((item: any) => item.release_ref === release.release_ref)?.evidence).toBe("approved");
  // The approve answer carries the refusal (409: release version, bundle head, evidence or the native Agent Registry
  // record state); fail on it at once instead of polling the stage for 300 s.
  const approved = controller.waitForResponse(response => response.request().method() === "POST"
    && new URL(response.url()).pathname === `/v1/control/releases/${encodeURIComponent(release.release_ref)}/approve`);
  await row.getByRole("button", { name: "Approve", exact: true }).click();
  const answer = await approved;
  expect(answer.status(), await answer.text()).toBe(200);
  await expect.poll(async () => (await api(controller, `/v1/control/releases?scope_ref=${scope}`)).body
    .find((item: any) => item.release_ref === release.release_ref)?.stage, { timeout: 300_000, intervals: [2000, 5000] }).toBe("approved");
  return release;
}
test("separate Administrator, Builder and Operator complete signed CI, nomination, exact approval and live verification", async ({ page, request, browser }) => {
  expect((await request.get("/v1/scopes")).status()).toBe(401);
  expect((await request.get("/v1/scopes", { headers: { "X-AIGP-Subject": "forged", "X-AIGP-Actions": "*", "X-AIGP-Scopes": "*" } })).status()).toBe(401);
  const adminFile = process.env.AIGP_CONSOLE_ADMIN_CREDENTIALS_FILE;
  if (!adminFile) throw new Error("The full deployment journey requires a separate Administrator credential file.");
  await login(page, JSON.parse(readFileSync(adminFile, "utf8")), true, "/control");
  const administrator = (await api(page, "/v1/session")).body;
  expect(administrator.console_roles).toEqual(["admin"]);
  const administratorBuildRead = await api(page, "/v1/build/systems");
  const administratorExecuteRead = await api(page, "/v1/execute/deployment-reviews");
  // roles.json (CON-1 separation of duties): the Administrator (Controller) holds no build:read or execute:read.
  expect(administratorBuildRead.status).toBe(403);
  expect(administratorExecuteRead.status).toBe(403);
  for (const action of ["build:edit", "build:test", "build:submit-ci", "build:nominate", "execute:prepare", "execute:approve", "execute:promote"]) {
    expect(administrator.actions).not.toContain(action);
  }
  const administratorBuildTest = await api(page, "/v1/build/systems/system%3Areference/test", "POST", { mode: "local" });
  const administratorPrepare = await api(page, "/v1/execute/deployment-reviews", "POST",
    { candidate_ref: "candidate:role-boundary", target_ref: "target:role-boundary" });
  const administratorApproval = await api(page, "/v1/execute/deployment-reviews/review%3Arole-boundary/approval", "POST",
    { expected_plan_digest: "b".repeat(64) });
  expect(administratorBuildTest.status).toBe(403);
  expect(administratorPrepare.status).toBe(403);
  expect(administratorApproval.status).toBe(403);
  test.info().annotations.push({ type: "live-administrator-separation", description: JSON.stringify({
    roles: administrator.console_roles, build_read_status: administratorBuildRead.status,
    execute_read_status: administratorExecuteRead.status, build_test_status: administratorBuildTest.status,
    execute_prepare_status: administratorPrepare.status, execute_approval_status: administratorApproval.status,
    scope: "Administrator reads of Build and Execute are denied; Builder testing and Operator preparation/approval remain separately granted. The owner's combined roles remain independently covered.",
  }) });
  const administratorNavigation = page.getByRole("navigation", { name: "AIGP workspaces", exact: true });
  await expect(administratorNavigation.getByRole("link", { name: "Control", exact: true })).toBeVisible();
  for (const name of ["Build", "Execute"]) await expect(administratorNavigation.getByRole("link", { name, exact: true })).toHaveCount(0);
  for (const route of ["/build", "/execute"]) {
    await page.goto(route);
    await expect(page.getByRole("heading", { name: "Access restricted", exact: true })).toBeVisible();
  }
  test.info().annotations.push({ type: "live-administrator-read-only-navigation", description: JSON.stringify({
    roles: administrator.console_roles, hidden_links: ["Build", "Execute"], restricted_routes: ["/build", "/execute"],
    scope: "Actual hosted Administrator-only navigation; Build and Execute stay with the Builder and Operator groups.",
  }) });
  await page.goto("/control");
  await expect(page.getByRole("heading", { name: "Control profiles", exact: true })).toBeVisible();
  expect([401, 403]).toContain((await api(page, "/v1/session", "GET", undefined, "id_token")).status);
  expect((await api(page, "/v1/execute/live?scope_ref=application%3Aunassigned")).status).toBe(403);
  await page.getByRole("tab", { name: "Configure controls", exact: true }).click();
  await page.getByRole("button", { name: "Profile bindings and activation", exact: true }).click();
  await page.getByRole("tab", { name: "Application profile", exact: true }).click();
  await page.getByRole("button", { name: "Create draft", exact: true }).click();
  await expect(page.getByText("Draft saved.", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Resolve effective", exact: true }).click();
  await expect(page.getByText("Effective profile resolved.", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Run simulation", exact: true }).click();
  await expect(page.getByRole("button", { name: "Activate", exact: true })).toBeEnabled();
  await page.getByRole("button", { name: "Activate", exact: true }).click();
  await expect(page.getByText("Control profile activated.", { exact: false })).toBeVisible();
  const roleContexts: BrowserContext[] = [];
  async function rolePage(variable: string, path: string) {
    const context = await browser.newContext({ baseURL: process.env.AIGP_CONSOLE_URL });
    roleContexts.push(context);
    const role = await context.newPage();
    await login(role, JSON.parse(readFileSync(process.env[variable]!, "utf8")), true, path);
    return role;
  }
  const builder = await rolePage("AIGP_CONSOLE_BUILDER_CREDENTIALS_FILE", "/build");
  const operator = await rolePage("AIGP_CONSOLE_OPERATOR_CREDENTIALS_FILE", "/execute");
  // Separation of duties off (demo, hardening.toml): validate_hosted.py makes no second Operator; the Operator approves.
  const approver = process.env.AIGP_CONSOLE_APPROVER_CREDENTIALS_FILE ? await rolePage("AIGP_CONSOLE_APPROVER_CREDENTIALS_FILE", "/execute") : operator;
  try {
  const { system, edited, deliverySetup, builderSubject, candidate } = await submitCandidate(builder);
  expect(candidate.signature_ref).toContain(":kms:");
  expect(candidate.build_setup_digest).toBe(deliverySetup.digest);
  expect(candidate.build_setup_snapshot.sdk_ref).toBe(deliverySetup.sdk_ref);
  const ownerInputs = (await api(builder, `/v1/build/systems/${encodeURIComponent(system.system_ref)}/setup`)).body;
  expect(candidate.owner_configuration_digest).toBe(ownerInputs.owner_configuration_digest);
  expect(candidate.owner_configuration_snapshot).toEqual(ownerInputs.reviewed_owner_configurations);
  // The snapshot is Control's reviewed owner configuration records (Administrator Apply, control-configuration.spec),
  // not the delivery setup: a scope with no applied record (np's reference system) certifies {} with a null digest.
  expect(Object.keys(candidate.owner_configuration_snapshot).length > 0).toBe(ownerInputs.owner_configuration_digest !== null);
  for (const record of Object.values<any>(candidate.owner_configuration_snapshot)) expect(record.application_ref).toBe("application:reference");
  const target = (await api(builder, "/v1/build/targets")).body[0];
  await approveRelease(builder, page, candidate);
  await builder.getByRole("button", { name: "Nominate", exact: true }).click();
  await chooseOption(builder, /^Certified candidate/, candidate.candidate_ref);
  await chooseOption(builder, /^Nomination target/, target.display_name);
  const beforeNominationJobs = (await api(builder, "/v1/jobs")).body.map((item: any) => item.job_ref).sort();
  await builder.getByRole("button", { name: "Nominate for execution", exact: true }).click();
  await expect(builder.getByText("Nominated for execution", { exact: true })).toBeVisible();
  const nomination = (await api(builder, "/v1/build/nominations")).body.find((item: any) => item.candidate_ref === candidate.candidate_ref && item.target_ref === target.target_ref);
  expect(nomination.governance_digest).toBe(candidate.governance_digest);
  expect((await api(builder, "/v1/jobs")).body.map((item: any) => item.job_ref).sort()).toEqual(beforeNominationJobs);
  expect((await api(builder, "/v1/execute/deployment-reviews", "POST", { candidate_ref: candidate.candidate_ref, target_ref: target.target_ref })).status).toBe(403);
  await operator.goto("/execute?lifecycle=nominated");
  await chooseOption(operator, /^Certified candidate/, candidate.candidate_ref);
  await chooseOption(operator, /^Deployment target/, target.display_name);
  await operator.getByRole("button", { name: "Prepare deployment", exact: true }).click();
  await expect(operator).toHaveURL(/review=/);
  const ref = new URL(operator.url()).searchParams.get("review")!;
  const review = await poll(operator, "/v1/execute/deployment-reviews", reviews => reviews.find((item: any) => item.review_ref === ref), "ready");
  expect(review.receipt.previews.length).toBeGreaterThan(0);
  expect(review.receipt.readiness.every((check: any) => check.outcome === "passed")).toBe(true);
  expect((await api(operator, `/v1/execute/deployment-reviews/${encodeURIComponent(ref)}/execute`, "POST", { expected_plan_digest: review.plan_digest })).status).toBe(409);
  expect((await api(operator, `/v1/execute/deployment-reviews/${encodeURIComponent(ref)}/approval`, "POST", { expected_plan_digest: "0".repeat(64) })).status).toBe(409);
  // Separation of duties on: the preparing Operator cannot approve (403); a second Operator approves the exact plan.
  if (approver !== operator) expect((await api(operator, `/v1/execute/deployment-reviews/${encodeURIComponent(ref)}/approval`, "POST", { expected_plan_digest: review.plan_digest })).status).toBe(403);
  await approver.goto(`/execute?review=${encodeURIComponent(ref)}`);
  await expect(approver.getByRole("heading", { name: "Deployment review", exact: true })).toBeVisible();
  await approver.getByRole("button", { name: "Approve exact plan", exact: true }).click();
  await approver.getByRole("tab", { name: "Hook-up flow", exact: true }).click();
  await expect(approver.getByRole("button", { name: "Execute approved plan", exact: true })).toBeEnabled({ timeout: 20_000 });
  await operator.goto(`/execute?review=${encodeURIComponent(ref)}`);
  await expect(operator.getByRole("heading", { name: "Deployment review", exact: true })).toBeVisible();
  await operator.getByRole("tab", { name: "Hook-up flow", exact: true }).click();
  await expect(operator.getByRole("button", { name: "Execute approved plan", exact: true })).toBeEnabled({ timeout: 20_000 });
  await operator.getByRole("button", { name: "Execute approved plan", exact: true }).click();
  const verified = await poll(operator, "/v1/execute/deployment-reviews", reviews => reviews.find((item: any) => item.review_ref === ref), "verified");
  const proof = (await api(operator, `/v1/execute/evidence?journey_ref=${encodeURIComponent(verified.journey_ref)}`)).body;
  expect(proof.some((item: any) => item.attributes.release_marker === candidate.release_id)).toBe(true);
  await operator.reload();
  await operator.getByRole("tab", { name: "Running", exact: true }).click();
  await operator.getByRole("button", { name: "Execution timeline and evidence", exact: true }).click();
  await operator.getByRole("button", { name: "Verification evidence", exact: true }).click();
  await expect(operator.getByText("Post-deployment data path", { exact: true })).toBeVisible();
  const stale = await api(operator, "/v1/execute/deployment-reviews", "POST", { candidate_ref: candidate.candidate_ref, target_ref: target.target_ref });
  expect(stale.status).toBe(202);
  const staleReview = await poll(operator, "/v1/execute/deployment-reviews", reviews => reviews.find((item: any) => item.review_ref === stale.body.review_ref), "ready");
  const actor = (await api(operator, "/v1/session")).body.subject;
  execFileSync(resolve("../../../.venv/bin/python"), [
    resolve("../infra/tools/expire_validation_review.py"), "--account", process.env.AIGP_CONSOLE_TEST_ACCOUNT!,
    "--region", process.env.AIGP_CONSOLE_TEST_REGION ?? "us-west-2", "--outputs", process.env.AIGP_CONSOLE_OUTPUTS_FILE!,
    "--review", staleReview.review_ref, "--actor", actor,
  ], { stdio: "pipe" });
  expect((await api(operator, `/v1/execute/deployment-reviews/${encodeURIComponent(staleReview.review_ref)}/approval`, "POST", { expected_plan_digest: staleReview.plan_digest })).status).toBe(409);
  await operator.goto(`/execute?review=${encodeURIComponent(staleReview.review_ref)}`);
  await expect(operator.getByRole("button", { name: "Approve exact plan", exact: true })).toBeDisabled();
  await operator.getByRole("tab", { name: "Hook-up flow", exact: true }).click();
  await expect(operator.getByRole("button", { name: "Execute approved plan", exact: true })).toBeDisabled();
  const fleet = (await api(operator, "/v1/execute/fleet")).body;
  const deployed = fleet.find((item: any) => item.review_ref === verified.review_ref);
  expect(deployed.candidate_ref).toBe(candidate.candidate_ref);
  expect(deployed.setup_snapshot.version).toBe(edited.version);
  expect(deployed.delivery_setup_snapshot.digest).toBe(deliverySetup.digest);
  expect(deployed.delivery_setup_snapshot.owner_ref).toBe(builderSubject);
  expect(deployed.source_revision).toBe(candidate.source_revision);
  expect(deployed.deployed_by_ref).toBe((await api(operator, "/v1/session")).body.subject);
  expect(["reference-deployed", "unknown"]).toContain(deployed.runtime_status);
  expect(deployed.telemetry_status).toBe("unknown");
  const extraNomination = await api(builder, "/v1/build/nominations", "POST", {
    candidate_ref: candidate.candidate_ref, target_ref: target.target_ref,
  });
  expect(extraNomination.status).toBe(201);
  expect(extraNomination.body.nomination_ref).not.toBe(nomination.nomination_ref);
  const newerNomination = await api(builder, "/v1/build/nominations", "POST", {
    candidate_ref: candidate.candidate_ref, target_ref: target.target_ref,
  });
  expect(newerNomination.status).toBe(201);
  expect(newerNomination.body.nomination_ref).not.toBe(extraNomination.body.nomination_ref);
  expect(newerNomination.body.nominated_at).not.toBe(extraNomination.body.nominated_at);
  await operator.goto(`/execute?lifecycle=retiring&nomination=${encodeURIComponent(extraNomination.body.nomination_ref)}`);
  await operator.getByRole("button", { name: "Retire this nomination", exact: true }).click();
  await operator.getByRole("textbox", { name: "Retirement reason", exact: true }).fill("Withdraw only the duplicate acceptance nomination.");
  const retireBody = JSON.parse(await operator.getByRole("textbox", { name: "Nomination retirement JSON", exact: true }).inputValue());
  expect(retireBody.expected_nominated_at).toBe(extraNomination.body.nominated_at);
  expect(retireBody.expected_governance_digest).toBe(extraNomination.body.governance_digest);
  const retirementRequest = operator.waitForRequest(request => request.method() === "POST"
    && new URL(request.url()).pathname === `/v1/execute/nominations/${encodeURIComponent(extraNomination.body.nomination_ref)}/retire`);
  await operator.getByRole("button", { name: "Apply nomination retirement", exact: true }).click();
  const sentRetirement = await retirementRequest;
  await expect(operator.getByText("Nomination retired.", { exact: false })).toBeVisible();
  const replay = await api(operator, `/v1/execute/nominations/${encodeURIComponent(extraNomination.body.nomination_ref)}/retire`,
    "POST", retireBody, "access_token", sentRetirement.headers()["idempotency-key"]);
  expect(replay.status).toBe(200);
  expect(replay.body.state).toBe("retired");
  expect(replay.body.version).toBe(extraNomination.body.version + 1);
  const retained = (await api(operator, "/v1/execute/nominations")).body.find((item: any) => item.nomination_ref === nomination.nomination_ref);
  expect(retained.state).toBe("nominated");
  const retainedNewer = (await api(operator, "/v1/execute/nominations")).body.find((item: any) => item.nomination_ref === newerNomination.body.nomination_ref);
  expect(retainedNewer).toEqual(newerNomination.body);
  const retainedDeployment = (await api(operator, "/v1/execute/fleet")).body.find((item: any) => item.deployment_ref === deployed.deployment_ref);
  for (const field of ["candidate_ref", "review_ref", "setup_snapshot", "delivery_setup_snapshot", "lineage_refs", "evidence_refs", "source_revision"]) {
    expect(retainedDeployment[field]).toEqual(deployed[field]);
  }
  test.info().annotations.push({ type: "live-nomination-retirement", description: JSON.stringify({
    retired_nomination: extraNomination.body.nomination_ref, original_nomination: nomination.nomination_ref,
    newer_same_candidate_nomination_preserved: newerNomination.body.nomination_ref,
    same_key_replay_status: replay.status, original_deployment_lineage_preserved: true,
  }) });
  const releases = (await api(operator, "/v1/releases/agents")).body;
  expect(releases.some((item: any) => item.review_ref === verified.review_ref && item.deployment_status === "current")).toBe(true);
  await page.goto("/releases");
  await expect(page.getByRole("heading", { name: `AIGP ${releaseVersion}`, exact: true })).toBeVisible();
  // Exercise the application's refresh path without persisting tokens in test output.
  await page.evaluate(() => {
    const key = Object.keys(sessionStorage).find(key => key.startsWith("oidc.user:"))!;
    const user = JSON.parse(sessionStorage.getItem(key)!); user.expires_at = Math.floor(Date.now() / 1000) - 1;
    sessionStorage.setItem(key, JSON.stringify(user));
  });
  await page.reload();
  await expect(page.getByRole("heading", { name: `AIGP ${releaseVersion}`, exact: true })).toBeVisible({ timeout: 30_000 });
  await page.screenshot({ path: resolve(process.env.AIGP_CONSOLE_TEST_REPORT!, "../console.png"), fullPage: true });
  await page.getByRole("button", { name: /^Account menu / }).click();
  await page.getByText("Sign out", { exact: true }).click();
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible({ timeout: 30_000 });
  expect(await page.evaluate(() => Object.keys(sessionStorage).some(key => key.startsWith("oidc.user:")))).toBe(false);
  check("authentication-01", "authentication-02", "authentication-03", "authentication-04", "authentication-07", "authentication-08", "authentication-10", "control-07", "control-08", "control-09", "control-12", "build-06", "build-08", "build-09", "build-11", "build-12", "build-13", "execute-01", "execute-02", "execute-04", "execute-09", "execute-10", "execute-11", "execute-16", "cross-cutting-01", "cross-cutting-04");
  } finally { await Promise.all(roleContexts.map(context => context.close())); }
});

test("super-user reads cannot mutate and a scoped Execute user cannot mutate or read another scope", async ({ browser }) => {
  // Shared pools need a second artifact group without application:reference; validate_hosted.py says when it is absent.
  test.skip(!process.env.AIGP_CONSOLE_CROSSSCOPE_CREDENTIALS_FILE, "No cross-scope group in the authorization artifact");
  const superuser = JSON.parse(readFileSync(process.env.AIGP_CONSOLE_SUPERUSER_CREDENTIALS_FILE!, "utf8"));
  const other = JSON.parse(readFileSync(process.env.AIGP_CONSOLE_CROSSSCOPE_CREDENTIALS_FILE!, "utf8"));
  const context = await browser.newContext({ baseURL: process.env.AIGP_CONSOLE_URL });
  const page = await context.newPage();
  await login(page, superuser, true, "/fleet");
  await expect(page).toHaveURL(/\/dashboard/);
  await expect(page.getByRole("heading", { name: "Dashboards", exact: true })).toBeVisible();
  // The Super user reads every plane and mutates none (roles.json console-superuser: reads plus Owner admin).
  expect((await api(page, "/v1/build/systems")).status).toBe(200);
  expect((await api(page, "/v1/control/profiles?scope_ref=application%3Areference")).status).toBe(200);
  expect((await api(page, "/v1/execute/deployment-reviews")).status).toBe(200);
  expect((await api(page, "/v1/build/systems/system%3Areference/ci-runs", "POST", { source_provider_ref: "forbidden-superuser" })).status).toBe(403);
  expect((await api(page, "/v1/execute/deployment-reviews/review%3Aforbidden/approval", "POST", { expected_plan_digest: "0".repeat(64) })).status).toBe(403);
  const fleet = (await api(page, "/v1/execute/fleet")).body;
  expect(Array.isArray(fleet)).toBe(true);
  expect((await api(page, "/v1/releases/agents")).status).toBe(200);
  const jobRef = fleet.flatMap((item: any) => item.lineage_refs).find((ref: string) => ref.startsWith("job:"));
  expect(jobRef).toBeTruthy();
  const jobResponse = await api(page, `/v1/jobs/${encodeURIComponent(jobRef)}`);
  expect(jobResponse.status).toBe(200);
  const job = jobResponse.body;
  await context.close();
  const deniedContext = await browser.newContext({ baseURL: process.env.AIGP_CONSOLE_URL });
  const denied = await deniedContext.newPage();
  await login(denied, other, false);
  expect((await api(denied, "/v1/scopes")).body).toEqual([]);
  expect((await api(denied, `/v1/jobs/${encodeURIComponent(job.job_ref)}`)).status).toBe(403);
  expect((await api(denied, `/v1/execute/evidence?journey_ref=${encodeURIComponent(job.journey_ref)}`)).status).toBe(403);
  expect((await api(denied, "/v1/control/profiles?scope_ref=application%3Areference")).status).toBe(403);
  expect((await api(denied, "/v1/execute/deployment-reviews/review%3Aforbidden/approval", "POST", { expected_plan_digest: "0".repeat(64) })).status).toBe(403);
  await deniedContext.close();
  check("cross-cutting-01", "cross-cutting-02", "cross-cutting-17");
});

// T7.4: one receipt line per journey step, each naming its gap once. Demo-scope steps cite
// docs/ROADMAP.md "Demo-scope list" instead of running a screen that is out of the demo.
test("persona journeys name each gap once: Builder, Controller, Observer, finding and the other personas", async ({ browser }) => {
  const named = new Set<number>();
  function receipt(step: string, gaps: number[], outcome: "covered" | "demo-scope", detail: Record<string, unknown>) {
    for (const gap of gaps) {
      if (named.has(gap)) throw new Error(`Gap ${gap} is named twice in the journey receipt.`);
      named.add(gap);
    }
    test.info().annotations.push({ type: "journey-gap", description: JSON.stringify({ step, gaps, outcome, ...detail }) });
  }
  const roleActions: Record<string, string[]> = JSON.parse(readFileSync(new URL("../../infra/config/roles.json", import.meta.url), "utf8")).role_actions;
  const contexts: BrowserContext[] = [];
  async function persona(variable: string, path: string) {
    const file = process.env[variable];
    if (!file) throw new Error(`The persona journeys require ${variable}.`);
    const context = await browser.newContext({ baseURL: process.env.AIGP_CONSOLE_URL });
    contexts.push(context);
    const page = await context.newPage();
    await login(page, JSON.parse(readFileSync(file, "utf8")), true, path);
    return page;
  }
  try {
    // Builder to submitted: the Submit to CI journey runs in the first test; the submitted-state screens are out.
    receipt("builder-to-submitted", [60, 64], "demo-scope", { demo_scope: "Demo-scope list item 13 (owner decision, 7 Dec)" });

    // The first test submits and approves the release of its signed CI candidate before it nominates (approveRelease);
    // the Controller journey reads that release and opens it in the register.
    const builder = await persona("AIGP_CONSOLE_BUILDER_CREDENTIALS_FILE", "/build");
    const candidate = (await api(builder, "/v1/build/candidates")).body
      .filter((item: any) => item.system_ref === "system:reference" && item.state === "certified")
      .sort((a: any, b: any) => b.created_at.localeCompare(a.created_at))[0];
    expect(candidate, "the first test's signed CI candidate").toBeTruthy();
    const controller = await persona("AIGP_CONSOLE_ADMIN_CREDENTIALS_FILE", "/controller/reviews");
    await expect(controller.getByRole("heading", { name: "Candidate reviews", exact: true, level: 1 })).toBeVisible();
    const scope = "application%3Areference";
    const release = (await api(controller, `/v1/control/releases?scope_ref=${scope}`)).body
      .find((item: any) => item.candidate_ref === candidate.candidate_ref);
    expect(["approved", "deployed"], "the first test's approved release").toContain(release?.stage);
    await controller.goto("/controller/registry");
    await controller.getByRole("button", { name: `View ${release.release_ref}`, exact: true }).click();
    await expect(controller.getByRole("heading", { name: release.release_ref, exact: true })).toBeVisible();
    receipt("controller-evidence-candidate-register", [28], "covered", { release_ref: release.release_ref, stage: release.stage });
    receipt("controller-history", [17], "demo-scope", { demo_scope: "Demo-scope list item 17 (owner decision, 7 Dec)" });

    // Owner decision 12 Dec: the Executor holds the former Observer's actions (hitl:decide, findings:raise).
    const observer = await persona("AIGP_CONSOLE_OPERATOR_CREDENTIALS_FILE", "/observer");
    await expect(observer.getByRole("heading", { name: "Platform view", exact: true })).toBeVisible();
    const view = await api(observer, "/v1/observer/platform");
    expect(view.status).toBe(200);
    expect((await api(observer, "/v1/build/systems")).status).toBe(403);
    expect((await api(observer, `/v1/control/profiles?scope_ref=${scope}`)).status).toBe(403);
    const observerSession = (await api(observer, "/v1/session")).body;
    expect(observerSession.actions).toEqual([...roleActions["console-operator"]].sort());
    const raised = await api(observer, "/v1/observer/findings", "POST", { application_ref: "application:reference", severity: "info",
      summary: "T7.4 hosted journey finding", trace_ref: null, resource_ref: null });
    expect(raised.status).toBe(201);
    expect(raised.body.event_ref).toBeTruthy();
    await observer.reload();
    await expect(observer.getByRole("cell", { name: raised.body.event_ref, exact: true })).toBeVisible();
    receipt("observer-view-and-finding", [42], "covered", { finding_ref: raised.body.finding_ref, eventbridge_event_ref: raised.body.event_ref,
      rows: view.body.rows.length });
    receipt("finding-review", [63], "demo-scope", { demo_scope: "Demo-scope list item 13 (owner decision, 7 Dec)" });

    const identityAdmin = await persona("AIGP_CONSOLE_IDENTITY_ADMIN_CREDENTIALS_FILE", "/admin/users");
    await expect(identityAdmin.getByRole("heading", { name: "Users", exact: true })).toBeVisible();
    const identitySession = (await api(identityAdmin, "/v1/session")).body;
    expect(identitySession.actions).toEqual([...roleActions["console-identity-admin"]].sort());
    expect((await api(identityAdmin, "/v1/build/systems")).status).toBe(403);
    receipt("role-table-single-owner", [18], "covered", { checked_groups: ["console-operator", "console-identity-admin"], owner: "apps/console/infra/config/roles.json" });
    // Builder, Operator and Controller run in the first test; the Executor's observer view and the Owner here.
    receipt("five-persona-journeys", [36], "covered", { personas: ["builder", "executor", "controller", "admin"] });
  } finally { await Promise.all(contexts.map(context => context.close())); }
});
