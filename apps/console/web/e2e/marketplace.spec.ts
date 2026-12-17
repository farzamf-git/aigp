/** Controlled owner projections and mutations; no live-provider acceptance claim. */
import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import fixtureData from "./fixtures/marketplace.json" with { type: "json" };

const application = "application:controlled", environment = "environment:controlled", authority = "application-environment:controlled";
const prefix = `/v1/marketplace/applications/${application}/environments/${environment}`;
type Call = { path: string; method: string; body: any };

async function fixture(page: Page, readOnly = false) {
  const controlled = structuredClone(fixtureData);
  const calls: Call[] = [], errors: string[] = [];
  const actions = readOnly ? ["marketplace:read"] : ["marketplace:read", "marketplace:download", "marketplace:generate", "marketplace:publish", "build:read", "build:edit", "build:submit-ci"];
  let generated = false;
  await page.addInitScript(scope => sessionStorage.setItem("aigp.console.scope", scope), authority);
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/v1/**", async route => {
    const request = route.request(), url = new URL(request.url()), path = decodeURIComponent(url.pathname);
    const body = request.postData() ? request.postDataJSON() : undefined;
    calls.push({ path, method: request.method(), body });
    let value: unknown;
    if (path === "/v1/session") value = { subject: "principal:controlled", actions,
      scope_refs: [authority], action_scope_refs: Object.fromEntries(actions.map(action => [action, [authority]])),
      console_roles: [readOnly ? "observer" : "builder"], visible_sections: ["overview", "catalogue", "build", "onboarding"] };
    else if (path === "/v1/scopes") value = [{ safe_ref: authority, scope_type: "application", display_name: "Controlled application",
      security_domain_ref: "security-domain:local", application_ref: application, environment_ref: environment, environment }];
    else if (path === prefix + "/options") value = controlled.options;
    else if (path === prefix + "/assets" && request.method() === "GET") value = {
      items: controlled.assets.filter(asset => !url.searchParams.get("state") || asset.state === url.searchParams.get("state")),
      next_cursor: null, has_more: false, coverage: "complete",
    };
    else if (path === prefix + "/assets" && request.method() === "POST") {
      expect(body.schema_version).toBe("aigp.onboarding.v1"); expect(body.expected_revision).toBe(0);
      value = { ...controlled.assets[0], ref: "asset-version:new", revision: 1, state: "draft", manifest: body.payload.manifest };
    }
    else if (path === prefix + "/generations" && request.method() === "GET") value = { items: generated ? [{
      ref: controlled.project.ref, scope_ref: authority, revision: controlled.project.revision, project_name: controlled.project.spec.project_name,
      system_ref: controlled.project.system_ref, bundle_digest: controlled.project.bundle.bundle_digest,
      edited_digest: controlled.project.edited_digest, source_revision: controlled.project.source_revision,
      asset_lock: controlled.project.bundle.asset_lock, previous_generation_ref: null, created_at: controlled.project.created_at,
    }] : [], next_cursor: null };
    else if (path === prefix + "/generations" && request.method() === "POST") {
      expect(body.payload.asset_version_ref).toBe(controlled.assets[0].ref);
      expect(body.payload.adapter_ref).toBe("adapter:aigp-callable@1");
      expect(body.payload.parameters).toEqual({});
      expect(body.payload.system_ref).toBe(controlled.project.system_ref);
      expect(Object.keys(body.payload).sort()).toEqual(["adapter_ref", "asset_version_ref", "parameters", "previous_generation_ref", "project_name", "system_ref"]);
      controlled.project.spec.project_name = body.payload.project_name; generated = true; value = controlled.project;
    }
    else if (path === `${prefix}/generations/${controlled.project.ref}/source`) {
      expect(body.subject_ref).toBe(controlled.project.ref);
      expect(body.expected_revision).toBe(controlled.project.revision);
      controlled.project = { ...controlled.project, revision: controlled.project.revision + 1,
        source_revision: body.payload.source_revision, source_digest: body.payload.source_digest };
      value = controlled.project;
    }
    else if (path === `${prefix}/generations/${controlled.project.ref}` && request.method() === "PATCH") {
      expect(body.subject_ref).toBe(controlled.project.ref);
      expect(body.expected_revision).toBe(controlled.project.revision);
      expect(body.payload.files.find((file: { path: string }) => file.path === "ci.json").content).toBe(controlled.project.bundle.files.find(file => file.path === "ci.json")!.content);
      controlled.project = { ...controlled.project, revision: controlled.project.revision + 1,
        edited_files: body.payload.files, edited_digest: "sha256:" + "b".repeat(64) };
      value = controlled.project;
    }
    else if (path === `${prefix}/generations/${controlled.project.ref}`) value = controlled.project;
    else if (path === `/v1/build/systems/${controlled.project.system_ref}/setup`) value = controlled.setup;
    else if (path === "/v1/execute/fleet" || path === "/v1/build/systems") value = [];
    else if (path.startsWith("/v1/onboarding/applications/")) value = { items: [], next_cursor: null };
    else return route.fulfill({ status: 500, json: { detail: `Unexpected controlled route ${path}` } });
    await route.fulfill({ status: 200, json: value });
  });
  return { controlled, calls, errors };
}

async function choose(page: Page, label: string, name: string) {
  await page.getByRole("button", { name: new RegExp(`^${label}(?: |$)`) }).click();
  await page.getByRole("option", { name, exact: true }).click();
}

test("catalogue version → governed project → edit → source binding keeps its payloads and accessible layout", async ({ page }) => {
  const state = await fixture(page);
  await page.goto("/catalogue");
  await expect(page.getByRole("heading", { name: "Blueprint catalogue", level: 1 })).toBeVisible();
  await page.getByRole("radio", { name: /Inspect Request Service 1.0.0/ }).check();
  await expect(page.getByText("Version 1.0.0", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Use this exact version" }).click();
  await choose(page, "Governed Build system", state.controlled.project.system_ref);
  await page.getByRole("textbox", { name: "Project name", exact: true }).fill("controlled_agent");
  await page.getByRole("button", { name: "Generate editable project" }).click();
  await expect(page.getByRole("heading", { name: "Editable source" })).toBeVisible();
  const editor = page.getByRole("textbox", { name: "Application source draft" });
  await editor.fill((await editor.inputValue()) + "\n# controlled editable source\n");
  await expect(page.getByRole("button", { name: "Bind source for certification" })).toBeDisabled();
  await page.getByRole("button", { name: "Apply source edits" }).click();
  await expect(page.getByRole("button", { name: "Bind source for certification" })).toBeEnabled();
  await page.getByRole("textbox", { name: "Checked-out source revision" }).fill("application-commit-controlled");
  await page.getByRole("textbox", { name: "Source artifact digest" }).fill("sha256:" + "a".repeat(64));
  await page.getByRole("button", { name: "Bind source for certification" }).click();
  await expect(page.getByText("application-commit-controlled", { exact: true }).first()).toBeVisible();
  await choose(page, "Generated file", "ci.json");
  await expect(page.getByRole("textbox", { name: "Inherited configuration (read only)" })).not.toBeEditable();
  expect(state.calls.filter(call => call.method !== "GET").map(call => call.path)).toEqual([
    prefix + "/generations", prefix + "/generations/" + state.controlled.project.ref,
    prefix + "/generations/" + state.controlled.project.ref + "/source",
  ]);
  const violations = (await new AxeBuilder({ page }).analyze()).violations.filter(item => ["serious", "critical"].includes(item.impact ?? ""));
  expect(violations).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  expect(state.errors).toEqual([]);
  await page.screenshot({ path: test.info().outputPath("marketplace-developer.png"), fullPage: true });
});

test("observer catalogue shows authorized metadata without source artifacts or mutable lifecycle controls", async ({ page }) => {
  const state = await fixture(page, true);
  await page.goto("/catalogue");
  await expect(page.getByRole("heading", { name: "Blueprint catalogue", level: 1 })).toBeVisible();
  await page.getByRole("radio", { name: /Inspect Request Service 1.0.0/ }).check();
  await expect(page.getByRole("button", { name: /Generate editable project|Download exact template|Publish draft version/ })).toHaveCount(0);
  await expect(page.getByRole("tab", { name: "Publish and review" })).toHaveCount(0);
  await page.getByRole("tab", { name: "Application projects" }).click();
  await expect(page.getByRole("button", { name: "Generate editable project" })).toBeDisabled();
  expect(state.calls.every(call => call.method === "GET" && !call.path.endsWith("/artifact"))).toBe(true);
  expect(state.errors).toEqual([]);
});
