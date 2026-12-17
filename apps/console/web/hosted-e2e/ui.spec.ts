// Hosted e2e: the live shell, configuration failure, Cognito sign-in errors and refresh-token recovery.
import { expect, type BrowserContext, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { test, login, api, check, releaseVersion } from "./helpers";
import { expectStudioFits } from "../e2e/studioLayout";

test.setTimeout(480_000);
function roleCredentials(variable: string) {
  const file = process.env[variable];
  if (!file) throw new Error(`Hosted role validation requires ${variable}.`);
  const credentials = JSON.parse(readFileSync(file, "utf8"));
  if (!credentials.username || !credentials.password) throw new Error(`Hosted role credentials are incomplete: ${variable}.`);
  return credentials;
}
async function renderedPlane(page: Page, route: string, heading: string) {
  await expect(page.getByRole("heading", { name: heading, exact: true })).toBeVisible();
  if (route === "/") {
    await expect(page.getByRole("navigation", { name: "AIGP destinations", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Recent work", exact: true })).toHaveCount(0);
  } else if (route === "/control") {
    await page.getByRole("tab", { name: "Configure controls", exact: true }).click();
    await page.getByRole("button", { name: "Profile bindings and activation", exact: true }).click();
    await expect(page.getByRole("tab", { name: "Enterprise baseline", exact: true })).toHaveAttribute("aria-selected", "true");
    await expect(page.getByRole("textbox", { name: "Identity configuration", exact: true })).toHaveValue(/identity_profile_ref/);
    await expect(page.getByRole("button", { name: "Save universal controls", exact: true })).toBeVisible();
  } else if (route === "/build") {
    await expect(page.getByRole("heading", { name: "Universal controls (locked)", exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Compose", exact: true }).click();
    await expect(page.getByRole("textbox", { name: "System manifest", exact: true })).toHaveValue(/^\s*\{/);
    await expect(page.getByRole("textbox", { name: "Agents configuration", exact: true })).toHaveValue(/agent_ref/);
  } else if (route === "/execute") {
    await expect(page.getByRole("tab", { name: "Exact plan and approval", exact: true })).toHaveAttribute("aria-selected", "true");
    await page.getByRole("tab", { name: "Running", exact: true }).click();
    await expect(page.getByRole("tab", { name: "Running", exact: true })).toHaveAttribute("aria-selected", "true");
    for (const label of ["Exact plan and approval", "Hook-up flow", "Retiring", "Observability wiring"]) await expect(page.getByRole("tab", { name: label, exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: /^Deployment tracking \(\d+\)$/ })).toBeVisible();
  } else if (route === "/fleet") {
    await page.getByRole("button", { name: "Registered deployment inventory", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Current deployments", exact: false })).toBeVisible();
    await expect(page.getByRole("table").last()).toBeVisible();
  } else if (route === "/dashboard") {
    await expect(page.getByRole("heading", { name: "Choose a dashboard", exact: true })).toBeVisible();
    await expect(page.getByRole("tab")).toHaveCount(0);
  } else if (route === "/observability") {
    await expect(page.locator(".observability-workspace")).toBeVisible();
    await expect(page.getByRole("textbox", { name: "Find a resource", exact: true })).toBeVisible();
  } else if (route === "/hitl") {
    await expect(page.getByRole("heading", { name: "Waiting for human input", exact: true })).toBeVisible();
  } else {
    await expect(page.getByRole("heading", { name: `AIGP ${releaseVersion}`, exact: true })).toBeVisible();
  }
}
async function accessibility(page: Page, route: string, role: string, width: number) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  const findings = results.violations.map(item => ({ id: item.id, impact: item.impact, targets: item.nodes.map(node => node.target) }));
  test.info().annotations.push({ type: "a11y-findings", description: JSON.stringify({ route, role, width, violations: findings }) });
  expect(results.violations.filter(item => ["critical", "serious"].includes(item.impact ?? "")), JSON.stringify(findings)).toEqual([]);
}

test("live four-role shell, visual plane outputs, cabinets, keyboard, narrow layouts and accessibility", async ({ page, browser }) => {
  const contexts: BrowserContext[] = [];
  try {
  await login(page, undefined, true, "/releases");
  await expect(page).toHaveURL(/\/releases$/);
  await page.getByRole("link", { name: `Console ${releaseVersion}`, exact: true }).click();
  await expect(page.getByRole("heading", { name: `AIGP ${releaseVersion}`, exact: true })).toBeVisible();
  async function rolePage(variable: string, path: string) {
    const context = await browser.newContext({ baseURL: process.env.AIGP_CONSOLE_URL, viewport: { width: 1440, height: 950 } });
    contexts.push(context);
    const rolePage = await context.newPage();
    await login(rolePage, roleCredentials(variable), true, path);
    return rolePage;
  }
  const builder = await rolePage("AIGP_CONSOLE_BUILDER_CREDENTIALS_FILE", "/build");
  const operator = await rolePage("AIGP_CONSOLE_OPERATOR_CREDENTIALS_FILE", "/execute");
  const superuser = await rolePage("AIGP_CONSOLE_SUPERUSER_CREDENTIALS_FILE", "/fleet");
  const planes = [
    { page, role: "administrator", route: "/", heading: "Assistant" },
    { page, role: "administrator", route: "/control", heading: "Control profiles" },
    { page: builder, role: "builder", route: "/build", heading: "Build a system" },
    { page: operator, role: "operator", route: "/execute", heading: "Agent execution" },
    { page: superuser, role: "superuser", route: "/fleet", heading: "Dashboards" },
    { page: superuser, role: "superuser", route: "/dashboard", heading: "Dashboards" },
    { page: superuser, role: "superuser", route: "/observability", heading: "Observability" },
    { page: superuser, role: "superuser", route: "/hitl", heading: "Human review" },
    { page, role: "administrator", route: "/releases", heading: "Releases" },
  ];
  for (const plane of planes) {
    await plane.page.goto(plane.route); await renderedPlane(plane.page, plane.route, plane.heading);
    await accessibility(plane.page, plane.route, plane.role, 1440);
  }
  const reviewTrigger = operator.getByRole("button", { name: /^Deployment review / });
  async function reselectCurrentReview() {
    await reviewTrigger.click();
    const selectedOption = operator.getByRole("option", { selected: true });
    await expect(selectedOption).toHaveCount(1);
    const popup = operator.locator('[data-open="true"]').filter({ has: selectedOption });
    await selectedOption.scrollIntoViewIfNeeded();
    await expect.poll(() => popup.evaluate(element => element.getAnimations({ subtree: true })
      .filter(animation => animation.pending || animation.playState === "running").length)).toBe(0);
    await selectedOption.click();
    await expect(reviewTrigger).toHaveAttribute("aria-expanded", "false");
    await expect(selectedOption).not.toBeVisible();
  }
  const reviews = (await api(operator, "/v1/execute/deployment-reviews")).body;
  expect(reviews.length).toBeGreaterThan(0);
  await operator.goto(`/execute?review=${encodeURIComponent(reviews[0].review_ref)}`);
  await reselectCurrentReview();
  const selectedReviewUrl = operator.url();
  const selectedReviewHistory = await operator.evaluate(() => history.length);
  await reselectCurrentReview();
  expect(operator.url()).toBe(selectedReviewUrl);
  expect(await operator.evaluate(() => history.length)).toBe(selectedReviewHistory);
  test.info().annotations.push({ type: "native-review-selection", description: JSON.stringify({
    role: "operator", pointer_selections: 2, popup_closed: true, same_review_history_unchanged: true,
    scope: "Real hosted dropdown selection only; no approval or execution.",
  }) });
  const boundaryResults = [];
  for (const [rolePage, role, route, endpoint] of [
    [builder, "builder", "/execute", "/v1/execute/deployment-reviews"],
    [operator, "operator", "/build", "/v1/build/systems"],
    [operator, "operator", "/control", "/v1/control/profiles"],
  ] as const) {
    await rolePage.goto(route);
    await expect(rolePage.getByRole("heading", { name: "Access restricted", exact: true })).toBeVisible();
    const status = (await api(rolePage, endpoint)).status;
    expect(status).toBe(403);
    boundaryResults.push({ role, route, endpoint, status });
  }
  test.info().annotations.push({ type: "live-role-boundaries", description: JSON.stringify(boundaryResults) });
  await page.getByRole("tab", { name: "Deployed agents", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Agent releases", exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "AIGP platform", exact: true }).click();
  await page.getByRole("button", { name: /^Authorized scope/ }).click();
  const applicationOption = page.getByRole("option", { name: /Reference application/ });
  await expect(applicationOption).toHaveCount(1);
  await applicationOption.click();
  await page.reload();
  await expect(page.getByRole("button", { name: /Authorized scope Reference application/ })).toBeVisible();
  await page.getByRole("button", { name: /^Authorized scope/ }).focus();
  await page.keyboard.press("Space"); await page.keyboard.press("ArrowDown"); await page.keyboard.press("Enter");
  await page.setViewportSize({ width: 1440, height: 950 });
  await page.goto("/control"); await renderedPlane(page, "/control", "Control profiles");
  const identityConfiguration = page.getByRole("textbox", { name: "Identity configuration", exact: true });
  const originalIdentity = await identityConfiguration.inputValue();
  const unsavedIdentity = JSON.stringify({ ...JSON.parse(originalIdentity), identity_profile_ref: "identity:unsaved-cabinet-edit@2" }, null, 2);
  await identityConfiguration.fill(unsavedIdentity);
  await page.getByRole("button", { name: "Architecture cabinet", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Architecture", exact: true })).toBeVisible();
  await expectStudioFits(page, "control");
  await expect(identityConfiguration).toHaveValue(unsavedIdentity);
  await page.getByRole("button", { name: "Close architecture cabinet", exact: true }).click();
  await expect(identityConfiguration).toHaveValue(unsavedIdentity);
  await identityConfiguration.fill(originalIdentity);
  await builder.setViewportSize({ width: 1440, height: 950 });
  await builder.goto("/build?stage=compose");
  const manifest = builder.getByRole("textbox", { name: "System manifest", exact: true }), original = await manifest.inputValue();
  const edited = JSON.parse(original); edited.version += 1;
  const unsaved = JSON.stringify(edited, null, 2);
  await manifest.fill(unsaved);
  for (const cabinet of ["Architecture", "Guides", "Lineage"]) {
    const trigger = builder.getByRole("button", { name: `${cabinet} cabinet`, exact: true });
    await trigger.focus(); await builder.keyboard.press("Enter");
    await expect(builder.getByRole("heading", { name: cabinet, exact: true })).toBeVisible();
    await expectStudioFits(builder, "build");
    await expect(manifest).toHaveValue(unsaved);
    await builder.getByRole("button", { name: `Close ${cabinet.toLowerCase()} cabinet`, exact: true }).click();
    await expect(manifest).toHaveValue(unsaved);
  }
  await manifest.fill(original);
  await builder.setViewportSize({ width: 390, height: 844 });
  const more = builder.getByRole("button", { name: "More options", exact: true });
  if (await more.isVisible()) {
    await more.click(); await expect(builder.getByRole("list", { name: "Console options" })).toBeVisible();
    await builder.getByRole("button", { name: "Close options", exact: true }).click();
  } else {
    await expect(builder.getByRole("link", { name: `SDK ${releaseVersion}`, exact: true })).toBeVisible();
    await builder.getByRole("button", { name: /^Account menu / }).click();
    await expect(builder.getByText("Sign out", { exact: true })).toBeVisible(); await builder.keyboard.press("Escape");
  }
  const navigation = builder.getByRole("navigation", { name: "AIGP workspaces", exact: true });
  const buildLink = navigation.getByRole("link", { name: "Build", exact: true });
  if (!await buildLink.isVisible()) await builder.getByRole("button", { name: "Open navigation", exact: true }).click();
  await buildLink.click();
  await expect(buildLink).not.toBeVisible();
  for (const width of [320, 768, 1440]) {
    for (const plane of planes) {
      await plane.page.setViewportSize({ width, height: 950 });
      await plane.page.goto(plane.route); await renderedPlane(plane.page, plane.route, plane.heading);
      if (width === 320) await accessibility(plane.page, plane.route, plane.role, width);
      expect(await plane.page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth), `${plane.role} ${plane.route} at ${width}px`).toBeLessThanOrEqual(1);
    }
  }
  // One screenshot batch after all functional, keyboard, layout and axe checks.
  await builder.setViewportSize({ width: 390, height: 844 }); await builder.goto("/build");
  await renderedPlane(builder, "/build", "Build a system");
  await builder.screenshot({ path: resolve(process.env.AIGP_CONSOLE_TEST_REPORT!, "../mobile-build.png"), fullPage: true });
  await page.setViewportSize({ width: 1440, height: 950 }); await page.goto("/");
  await renderedPlane(page, "/", "Assistant");
  await expect(page.getByRole("button", { name: /^Authorized scope/ })).toBeVisible();
  await page.screenshot({ path: resolve(process.env.AIGP_CONSOLE_TEST_REPORT!, "../desktop-overview.png"), fullPage: true });
  await page.getByRole("button", { name: /^Account menu / }).click();
  await expect(page.getByText("Sign out", { exact: true })).toBeVisible();
  await page.getByText("Sign out", { exact: true }).click();
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible();
  expect(await page.evaluate(() => sessionStorage.getItem("aigp.console.scope"))).toBeNull();
  check("authentication-07", "shell-09", "shell-10", "shell-13", "shell-14", "shell-11", "shell-12", "cross-cutting-10", "cross-cutting-11", "cross-cutting-12", "cross-cutting-13", "cross-cutting-14");
  } finally { await Promise.all(contexts.map(context => context.close())); }
});

test("production configuration failure offers a working reload action", async ({ page }) => {
  await page.route("**/runtime-config.json", route => route.fulfill({ json: { mode: "oidc", version: "0.2.1" } }));
  await page.goto("/");
  await expect(page.getByText("Sign-in could not be completed.", { exact: false })).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toHaveCount(0);
  await page.unroute("**/runtime-config.json");
  await page.getByRole("button", { name: "Reload sign-in", exact: true }).click();
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible();
  check("authentication-11");
});

test("Cognito rejects a wrong password and exposes password recovery without sending mail", async ({ page }) => {
  const superuser = JSON.parse(readFileSync(process.env.AIGP_CONSOLE_SUPERUSER_CREDENTIALS_FILE!, "utf8"));
  await page.goto("/"); await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.locator('input[name="username"]:visible').fill(superuser.username);
  await page.locator('input[name="password"]:visible').fill("DeliberatelyWrong!123");
  await page.locator('input[name="signInSubmitButton"]:visible, button[type="submit"]:visible').first().click();
  await expect(page.locator('[id="loginErrorMessage"]:visible')).toHaveText(/Incorrect username or password|Invalid username or password/i);
  await page.getByRole("link", { name: /Forgot your password/i }).click();
  await expect(page).toHaveURL(/forgotPassword/);
  await expect(page.locator('input[name="username"]:visible')).toBeVisible();
  await expect(page.locator('input[type="submit"]:visible, button[type="submit"]:visible').first()).toBeVisible();
  check("authentication-05", "authentication-06");
});

test("an unusable refresh token returns to sign-in and can recover", async ({ page }) => {
  const superuser = JSON.parse(readFileSync(process.env.AIGP_CONSOLE_SUPERUSER_CREDENTIALS_FILE!, "utf8"));
  await login(page, superuser, true, "/");
  await page.evaluate(() => {
    const key = Object.keys(sessionStorage).find(key => key.startsWith("oidc.user:"))!;
    const user = JSON.parse(sessionStorage.getItem(key)!);
    user.expires_at = Math.floor(Date.now() / 1000) - 1;
    user.refresh_token = "invalid-refresh-token-for-ui-audit";
    sessionStorage.setItem(key, JSON.stringify(user));
  });
  await page.reload();
  await expect(page.getByText("Your session ended.", { exact: false })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  // Cognito may reuse this browser's valid provider session.
  await expect.poll(async () => await page.locator('input[name="username"]:visible').isVisible() || await page.getByRole("button", { name: /^Authorized scope/ }).isVisible()).toBe(true);
  if (await page.locator('input[name="username"]:visible').isVisible()) {
    await page.locator('input[name="username"]:visible').fill(superuser.username);
    await page.locator('input[name="password"]:visible').fill(superuser.password);
    await page.locator('input[name="signInSubmitButton"]:visible, button[type="submit"]:visible').first().click();
  }
  await expect(page.getByRole("heading", { name: "Assistant", exact: true })).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: /^Account menu / }).click();
  await page.getByText("Sign out", { exact: true }).click();
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible();
  check("authentication-09");
});

test("a real builder can edit and validate but cannot approve deployment or activate controls", async ({ page }) => {
  const builder = JSON.parse(readFileSync(process.env.AIGP_CONSOLE_BUILDER_CREDENTIALS_FILE!, "utf8"));
  await login(page, builder, true, "/build?stage=compose");
  for (const name of ["Save manifest", "Bind active controls"]) await expect(page.getByRole("button", { name, exact: true })).toBeEnabled();
  await page.getByRole("button", { name: "CI and evaluations", exact: true }).click();
  await expect(page.getByRole("button", { name: "Validate system", exact: true })).toBeEnabled();
  const setup = await api(page, "/v1/build/systems/system%3Areference/setup");
  expect(setup.status).toBe(200);
  if (setup.body.setup) await expect(page.getByRole("button", { name: "Submit to CI", exact: true })).toBeEnabled();
  else await expect(page.getByRole("button", { name: "Submit to CI", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Validate system", exact: true }).click();
  await expect(page.getByText("System validation passed.", { exact: false })).toBeVisible();
  await page.goto("/control");
  await expect(page.getByRole("heading", { name: "Access restricted", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Create draft", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Activate", exact: true })).toHaveCount(0);
  expect((await api(page, "/v1/control/profiles")).status).toBe(403);
  await page.goto("/execute");
  await expect(page.getByRole("heading", { name: "Access restricted", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Prepare deployment", exact: true })).toHaveCount(0);
  expect((await api(page, "/v1/execute/deployment-reviews")).status).toBe(403);
  expect((await api(page, "/v1/execute/deployment-reviews/review:role-boundary/approval", "POST", { expected_plan_digest: "b".repeat(64) })).status).toBe(403);
  expect((await api(page, "/v1/execute/deployment-reviews", "POST", { candidate_ref: "candidate:role-boundary", target_ref: "target:role-boundary" })).status).toBe(403);
  await page.getByRole("button", { name: /^Account menu / }).click();
  await page.getByText("Sign out", { exact: true }).click();
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible();
  check("cross-cutting-01", "cross-cutting-17");
});
