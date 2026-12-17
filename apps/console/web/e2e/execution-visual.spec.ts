// Execute lifecycle e2e (mocked API): selection locks, readable tables and browser history.
import { expect, test, type Page } from "@playwright/test";
import seed from "./seed.json" with { type: "json" };
import { expectReadableTable } from "./table-readability";

// Controlled browser evidence: held HTTP responses expose navigation races
// without starting provider work or creating shared live infrastructure.
async function executionFixture(page: Page, operation: "prepare" | "approve" | "execute") {
  const application = "application:reference", environment = "environment:reference";
  const digest = "sha256:" + "a".repeat(64), now = new Date().toISOString();
  const candidates = ["original", "other"].map(id => ({
    candidate_ref: `candidate:${id}`, state: "certified", release_id: `release:${id}`,
    system_ref: "system:reference", system_digest: digest, control_profile_ref: "control:reference@1",
    control_profile_digest: digest, source_revision: `source:${id}`, signature_ref: `signature:${id}`,
    artifact_ref: `artifact:${id}`, artifact_digest: digest, ci_profile_ref: "ci:reference",
    governance_digest: digest, evidence_refs: [], created_at: now,
  }));
  const receipt = {
    intent: { target: { provider: "aws", scope_ref: "aws:reference", environment,
      principal_ref: "executor:reference", regions: ["us-west-2"] },
      allow_removals: false, allow_replacements: false, release: { ref: "release:original", digest },
      requirements: [{ check_id: "identity-bound", max_age_seconds: 120, recheck_before_each_step: true }] },
    readiness: [{ check_id: "identity-bound", outcome: "passed", observed_at: now,
      target: { provider: "aws", scope_ref: "aws:reference", environment, principal_ref: "executor:reference", regions: ["us-west-2"] } }],
    previews: [{ execution_ref: "operation:reference", effects: [], coverage_gaps: [], no_changes: true }],
  };
  const review = {
    review_ref: "review:original", application_ref: application, environment, candidate_ref: "candidate:original",
    target_ref: "target:reference", job_ref: "job:reference", state: operation === "execute" ? "approved" : "ready",
    plan_digest: digest, receipt, expires_at: new Date(Date.now() + 300_000).toISOString(),
    created_at: now, updated_at: now, evidence_refs: [], failure: null,
  };
  const reviews = [review, { ...structuredClone(review), review_ref: "review:other", candidate_ref: "candidate:other" }];
  const nominations = candidates.map(candidate => ({
    nomination_ref: `nomination:${candidate.candidate_ref}`, candidate_ref: candidate.candidate_ref,
    target_ref: "target:reference", application_ref: application, environment, state: "nominated",
    nominated_at: now, nominated_by_ref: "actor:builder", governance_digest: digest,
  }));
  const calls: { method: string; path: string; body: unknown; key?: string }[] = [];
  let release!: () => void, observed!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  const dispatched = new Promise<void>(resolve => { observed = resolve; });
  await page.route("**/v1/**", async route => {
    const request = route.request(), path = new URL(request.url()).pathname, method = request.method();
    const body = request.postData() ? request.postDataJSON() : null;
    calls.push({ method, path, body, key: request.headers()["idempotency-key"] });
    let value: unknown;
    if (method === "POST") {
      observed();
      await gate;
      if (operation === "prepare") {
        const prepared = { ...structuredClone(review), review_ref: "review:prepared" };
        const existing = reviews.findIndex(item => item.review_ref === prepared.review_ref);
        if (existing >= 0) reviews[existing] = prepared; else reviews.push(prepared);
        value = prepared;
      } else {
        review.state = operation === "approve" ? "approved" : "verified";
        value = review;
      }
    } else if (path === "/v1/session") value = {
      subject: "actor:operator", actions: ["execute:read", "execute:prepare", "execute:approve", "execute:promote", "fleet:read", "releases:read", "evidence:query"],
      scope_refs: [application, environment], action_scope_refs: null, console_roles: ["operator"],
      visible_sections: ["overview", "execute", "fleet", "releases"],
    };
    else if (path === "/v1/scopes") value = seed.scopes;
    else if (path === "/v1/execute/candidates") value = candidates;
    else if (path === "/v1/execute/targets") value = seed.targets;
    else if (path === "/v1/execute/nominations") value = nominations;
    else if (path === "/v1/execute/deployment-reviews") value = reviews;
    else if (path === "/v1/releases") value = [{
      version: "0.2.1", distributions: ["aigp-agentic-harness"], registry: "registry:reference",
      source_revision: "source:sdk", signature_ref: "signature:sdk", evidence_refs: [],
    }];
    else if (/^\/v1\/jobs\/[^/]+$/.test(path)) value = {
      job_ref: "job:reference", state: "succeeded", journey_ref: "journey:reference",
      scope_ref: application, evidence_refs: [], updated_at: now,
    };
    else value = [];
    await route.fulfill({ json: value });
  });
  return { release, dispatched, calls, digest, reviews };
}

test("Pending commands lock lifecycle selection without changing the bound payload or history", async ({ page }) => {
  test.setTimeout(60_000);
  for (const operation of ["prepare", "approve", "execute"] as const) {
    await page.unrouteAll({ behavior: "wait" });
    const fixture = await executionFixture(page, operation);
    try {
      await page.goto(operation === "prepare" ? "/execute" : operation === "approve" ? "/execute?review=review%3Aoriginal" : "/execute?review=review%3Aoriginal&lifecycle=apply");
      const active = operation === "execute" ? "Hook-up flow" : "Exact plan and approval";
      if (operation === "prepare") {
        await expect(page.getByRole("button", { name: "Prepare deployment", exact: true })).toBeDisabled();
        await page.getByRole("button", { name: "Inspect original", exact: true }).click();
      }
      const command = page.getByRole("button", {
        name: operation === "prepare" ? "Prepare deployment" : operation === "approve" ? "Approve exact plan" : "Execute approved plan",
        exact: true,
      });
      await expect(command).toBeEnabled();
      const origin = page.url(), initialHistory = await page.evaluate(() => history.length);
      await command.click();
      await fixture.dispatched;
      // The Hook-up flow tab has no other record to inspect; its review selector is the locked choice.
      const other = operation === "execute" ? null : page.getByRole("button", { name: "Inspect other", exact: true });
      if (other) await expect(other).toBeDisabled();
      if (operation === "prepare") {
        await expect(page.getByRole("button", { name: /^Certified candidate / })).toBeDisabled();
        await expect(page.getByRole("button", { name: /^Deployment target / })).toBeDisabled();
      } else await expect(page.getByRole("button", { name: /^Deployment review / })).toBeDisabled();
      for (const name of ["Exact plan and approval", "Hook-up flow", "Running", "Retiring", "Observability wiring"]) {
        const phase = page.getByRole("tab", { name, exact: true });
        if (name === active)
          await expect(phase).not.toHaveAttribute("aria-disabled", "true");
        else await expect(phase).toHaveAttribute("aria-disabled", "true");
      }
      if (other) await other.evaluate(element => (element as HTMLButtonElement).click());
      await page.getByRole("tab", { name: operation === "execute" ? "Exact plan and approval" : "Running", exact: true }).dispatchEvent("click");
      await expect(page).toHaveURL(origin);
      expect(await page.evaluate(() => history.length)).toBe(initialHistory);
      expect(fixture.calls.filter(call => call.method !== "GET")).toHaveLength(1);
      const request = fixture.calls.find(call => call.method === "POST")!;
      expect(request.path).toBe(operation === "prepare" ? "/v1/execute/deployment-reviews" :
        `/v1/execute/deployment-reviews/review%3Aoriginal/${operation === "approve" ? "approval" : "execute"}`);
      expect(request.body).toEqual(operation === "prepare"
        ? { candidate_ref: "candidate:original", target_ref: "target:reference" }
        : { expected_plan_digest: fixture.digest });
      if (operation !== "approve") expect(request.key).toBeTruthy();
      fixture.release();
      await expect(page.getByRole("button", { name: /^Deployment review / })).toBeEnabled();
      await expect(page.getByRole("tab", { name: "Exact plan and approval", exact: true })).not.toHaveAttribute("aria-disabled", "true");
      await expect(page).toHaveURL(operation === "prepare" ? /review=review%3Aprepared/ : /review=review%3Aoriginal/);
      expect(await page.evaluate(() => history.length)).toBe(initialHistory + (operation === "prepare" ? 1 : 0));
      await page.getByRole("tab", { name: "Running", exact: true }).click();
      const tracking = page.getByRole("button", { name: "Inspect other", exact: true });
      await expect(tracking).toBeEnabled();
      await tracking.click();
      await expect(page).toHaveURL(/review=review%3Aother/);
    } finally { fixture.release(); }
  }
});

test("Execute lifecycle tables preserve readable columns and keyboard scrolling at 320 pixels", async ({ page }) => {
  const fixture = await executionFixture(page, "prepare");
  await page.setViewportSize({ width: 320, height: 950 });
  await page.route("**/v1/execute/nominations", route => route.fulfill({ json: [
    { nomination_ref: "nomination:current", candidate_ref: "candidate:original", target_ref: "target:reference",
      application_ref: "application:reference", environment: "environment:reference", state: "nominated",
      nominated_at: new Date().toISOString(), nominated_by_ref: "actor:builder", governance_digest: fixture.digest },
    { nomination_ref: "nomination:retired", candidate_ref: "candidate:other", target_ref: "target:reference",
      application_ref: "application:reference", environment: "environment:reference", state: "retired",
      nominated_at: new Date().toISOString(), nominated_by_ref: "actor:builder", governance_digest: fixture.digest,
      retirement_reason: "Replaced by an approved version", retired_by_ref: "actor:operator" },
  ] }));
  try {
    await page.goto("/execute");
    await expectReadableTable(page, page.getByRole("table", { name: "Nominated for execution", exact: true }),
      [200, 165, 165, 190, 180], 1);
    await page.getByRole("tab", { name: "Running", exact: true }).click();
    await expectReadableTable(page, page.getByRole("table", { name: "Deployment tracking", exact: true }),
      [200, 135, 190, 170, 190], 2);
    await page.getByRole("tab", { name: "Retiring", exact: true }).click();
    await expectReadableTable(page, page.getByRole("table", { name: "Retired nomination history", exact: true }),
      [190, 190, 165, 135, 240], 1);
    await page.screenshot({ path: test.info().outputPath("execute-readable-mobile.png"), fullPage: true });
    expect(fixture.calls.every(call => call.method === "GET")).toBe(true);
  } finally { fixture.release(); }
});

test("A completed Execute request preserves browser Back selection within the execution workspace", async ({ page }) => {
  const fixture = await executionFixture(page, "prepare");
  try {
    await page.goto("/execute?review=review%3Aother&marker=older#evidence");
    const nominated = page.getByRole("tab", { name: "Exact plan and approval", exact: true });
    await nominated.click();
    await expect(nominated).toHaveAttribute("aria-selected", "true");
    const backSelection = page.url();
    await page.getByRole("tabpanel", { name: "Exact plan and approval", exact: true }).getByRole("button", { name: "Inspect original", exact: true }).click();
    await expect.poll(() => new URL(page.url()).searchParams.get("nomination")).toBe("nomination:candidate:original");
    await expect(page.getByRole("button", { name: "Prepare deployment", exact: true })).toBeEnabled();
    await page.getByRole("button", { name: "Prepare deployment", exact: true }).click();
    await fixture.dispatched;
    await page.goBack();
    await expect(page).toHaveURL(backSelection);
    const length = await page.evaluate(() => history.length);
    fixture.release();
    await expect(page.getByRole("tab", { name: "Running", exact: true })).not.toHaveAttribute("aria-disabled", "true");
    await expect(page).toHaveURL(backSelection);
    expect(await page.evaluate(() => history.length)).toBe(length);
    expect(fixture.calls.filter(call => call.method === "POST")).toHaveLength(1);
    expect(fixture.calls.find(call => call.method === "POST")?.body).toEqual({
      candidate_ref: "candidate:original", target_ref: "target:reference",
    });
    await page.getByRole("tab", { name: "Hook-up flow", exact: true }).click();
    await expect(page.getByRole("button", { name: "Deployment review review:other", exact: true })).toBeVisible();
    expect(new URL(page.url()).searchParams.get("review")).toBe("review:other");
    expect(new URL(page.url()).searchParams.get("marker")).toBe("older");
    expect(new URL(page.url()).hash).toBe("#evidence");
  } finally { fixture.release(); }
});

test("Nomination and lifecycle handlers preserve the current browser URL and avoid duplicate history entries", async ({ page }) => {
  const fixture = await executionFixture(page, "prepare");
  try {
    await page.goto("/execute?marker=rendered&tag=a#rendered");
    const nominated = page.getByRole("tab", { name: "Exact plan and approval", exact: true });
    await expect(nominated).toHaveAttribute("aria-selected", "true");
    const inspect = page.getByRole("tabpanel", { name: "Exact plan and approval", exact: true }).getByRole("button", { name: "Inspect original", exact: true });
    await expect(inspect).toBeEnabled();
    // Browser history may change before BrowserRouter commits a newer render.
    // This retains the old handler so it must use the current browser entry.
    await page.evaluate(() => history.replaceState(history.state, "", "/execute?marker=browser-current&tag=a&tag=b#browser-current"));
    await inspect.click();
    await expect.poll(() => new URL(page.url()).searchParams.get("nomination")).toBe("nomination:candidate:original");
    let current = new URL(page.url());
    expect(current.searchParams.get("marker")).toBe("browser-current");
    expect(current.searchParams.getAll("tag")).toEqual(["a", "b"]);
    expect(current.hash).toBe("#browser-current");
    const historyLength = await page.evaluate(() => history.length);
    await inspect.click();
    expect(await page.evaluate(() => history.length)).toBe(historyLength);
    await page.evaluate(() => {
      const current = new URL(window.location.href);
      current.searchParams.set("marker", "newer-tab-entry"); current.hash = "#newer-tab-entry";
      history.replaceState(history.state, "", current);
    });
    const executing = page.getByRole("tab", { name: "Running", exact: true });
    await executing.click();
    await expect(executing).toHaveAttribute("aria-selected", "true");
    current = new URL(page.url());
    expect(current.searchParams.get("marker")).toBe("newer-tab-entry");
    expect(current.searchParams.getAll("tag")).toEqual(["a", "b"]);
    expect(current.hash).toBe("#newer-tab-entry");
    expect(fixture.calls.filter(call => call.method === "POST")).toHaveLength(0);
  } finally { fixture.release(); }
});

test("A selected nomination survives reload and changing its candidate preserves the exact target", async ({ page }) => {
  const fixture = await executionFixture(page, "prepare");
  try {
    await page.goto("/execute");
    await page.getByRole("button", { name: "Inspect original", exact: true }).click();
    await page.reload();
    await expect(page.getByRole("button", { name: "Certified candidate candidate:original", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Deployment target AIGP reference stack", exact: true })).toBeVisible();
    const prepare = page.getByRole("button", { name: "Prepare deployment", exact: true });
    await expect(prepare).toBeEnabled();
    await page.getByRole("button", { name: "Certified candidate candidate:original", exact: true }).click();
    const option = page.getByRole("option", { name: /candidate:other/ });
    await expect(option).toBeVisible();
    await option.click();
    await expect(page.getByRole("button", { name: "Certified candidate candidate:other", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Deployment target AIGP reference stack", exact: true })).toBeVisible();
    await expect(prepare).toBeEnabled();
    await prepare.click();
    await fixture.dispatched;
    expect(fixture.calls.filter(call => call.method === "POST")).toHaveLength(1);
    expect(fixture.calls.find(call => call.method === "POST")?.body).toEqual({
      candidate_ref: "candidate:other", target_ref: "target:reference",
    });
    fixture.release();
    await expect(page).toHaveURL(/review=review%3Aprepared/);
  } finally { fixture.release(); }
});

test("Execute follows declared readiness requirements rather than inventing a mandatory check", async ({ page }) => {
  const fixture = await executionFixture(page, "approve");
  try {
    const receipt = fixture.reviews[0].receipt;
    receipt.readiness = [];
    (receipt.intent as any).requirements = [];
    await page.goto("/execute?review=review%3Aoriginal");
    const approve = page.getByRole("button", { name: "Approve exact plan", exact: true });
    await expect(approve).toBeEnabled();
    await page.getByRole("button", { name: "Readiness checks", exact: true }).click();
    await expect(page.getByText("This intent declares no prerequisite readiness checks.", { exact: true })).toBeVisible();
    (receipt.intent as any).requirements = [{ check_id: "identity-bound", max_age_seconds: 120 }];
    await page.reload();
    await expect(approve).toBeDisabled();
    await page.getByRole("button", { name: "Readiness checks", exact: true }).click();
    await expect(page.getByText("Required readiness reports are missing.", { exact: true })).toBeVisible();
    receipt.previews = [];
    await page.reload();
    await expect(approve).toBeDisabled();
    await page.getByRole("button", { name: "Provider effects", exact: true }).click();
    await expect(page.getByText("No resolved effects.", { exact: true })).toBeVisible();
    await expect(page.getByText("Provider confirmed no changes.", { exact: true })).toHaveCount(0);
    expect(fixture.calls.some(call => call.method === "POST")).toBe(false);
  } finally { fixture.release(); }
});

test("Release tabs retain the capability deep link and unrelated query parameters across reload", async ({ page }) => {
  const fixture = await executionFixture(page, "prepare");
  try {
    await page.goto("/releases?view=harnesses&harness=context&marker=preserved#harness-inspector");
    await expect(page.getByRole("tab", { name: "Capabilities", exact: true })).toHaveAttribute("aria-selected", "true");
    for (const [label, view] of [["AIGP platform", "platform"], ["Deployed agents", "agents"], ["Capabilities", "harnesses"]]) {
      await page.getByRole("tab", { name: label, exact: true }).click();
      await expect.poll(() => new URL(page.url()).searchParams.get("view")).toBe(view);
      expect(new URL(page.url()).searchParams.get("harness")).toBe("context");
      expect(new URL(page.url()).searchParams.get("marker")).toBe("preserved");
      expect(new URL(page.url()).hash).toBe("#harness-inspector");
      await page.reload();
      await expect(page.getByRole("tab", { name: label, exact: true })).toHaveAttribute("aria-selected", "true");
    }
    expect(fixture.calls.some(call => call.method !== "GET")).toBe(false);
  } finally {
    fixture.release();
  }
});

test("The plan check asks the Deployment Planning agent about the exact plan and the pinned bundles", async ({ page }) => {
  const fixture = await executionFixture(page, "approve");
  try {
    const bundle = { scope_ref: "hub", version: 6, bundle_digest: fixture.digest, published_at: new Date().toISOString() };
    await page.route("**/v1/execute/overview", route => route.fulfill({ json: { pinned_bundles: [bundle], spokes: [], shared_servers: [] } }));
    let asked: any = null;
    await page.route("**/v1/control/releases/deployment-plan", async route => {
      asked = route.request().postDataJSON();
      await route.fulfill({ json: { agent_id: "deployment_planning", status: "proposed", persona: "execute",
        summary: "The plan adds a model route from us-east-1; bundle v6 allows us-west-2 only.", answer: null,
        recommendations: ["Ask Control to publish a bundle that allows the route, or remove it."], proposed_configuration: {},
        cited_docs: [], rejected_citations: [], docs_pack_digest: null, evaluation: null, model_ref: null, prompt_version: "deployment_planning@1" } });
    });
    await page.goto("/execute?review=review%3Aoriginal");
    await expect(page.getByText(`v6`, { exact: false }).first()).toBeVisible();
    await page.getByRole("button", { name: "Check plan against bundles", exact: true }).click();
    await expect(page.getByText("bundle v6 allows us-west-2 only", { exact: false })).toBeVisible();
    await expect(page.getByRole("list", { name: "Plan check findings" })).toContainText("Ask Control to publish");
    expect(asked.persona).toBe("execute");
    expect(asked.scope_ref).toBe("application:reference");
    expect(asked.question).toContain("review:original");
    expect(asked.question).toContain(`hub v6 ${fixture.digest}`);
    if (test.info().project.name === "desktop") await page.screenshot({ path: "/tmp/s171/shots/plan-check.png", fullPage: true });
  } finally { fixture.release(); }
});
