// Hosted e2e: an owner account with explicit role assignments opens every authorized plane.
import { expect } from "@playwright/test";
import { resolve } from "node:path";
import { api, login, releaseVersion, sharedPool, test } from "./helpers";

test("owner account with explicit role assignments opens every authorized plane", async ({ page }) => {
  const bookmark = "/releases?view=harnesses&harness=identity#ownership";
  await login(page, undefined, true, bookmark);
  const returned = new URL(page.url());
  expect(returned.pathname + returned.search + returned.hash).toBe(bookmark);
  test.info().annotations.push({ type: "live-sign-in-bookmark", description: bookmark });
  const session = await api(page, "/v1/session");
  expect(session.status).toBe(200);
  // The shared pool's owner login is a single-group console-admin account. This tour needs one principal in
  // console-admin, console-builder and console-operator; the per-role specs cover each group separately.
  test.skip(sharedPool && !["builder", "operator"].every(role => session.body.console_roles.includes(role)),
    `Shared-pool owner has roles ${JSON.stringify(session.body.console_roles)}; the combined-role tour needs an owner in the admin, builder and operator groups.`);
  expect(session.body.console_roles).toEqual(expect.arrayContaining(["admin", "builder", "operator"]));
  // visible_sections is the server's legacy role projection. Additive workspace
  // access is established by exact server-issued actions and scoped API reads.
  expect(session.body.visible_sections).toEqual(expect.arrayContaining(["overview", "control", "build", "execute", "fleet", "releases"]));
  expect(session.body.actions).toEqual(expect.arrayContaining(["governance:manage", "build:nominate", "execute:approve", "execute:promote", "onboarding:read", "temporal:read"]));
  for (const action of ["onboarding:read", "temporal:read"]) {
    expect(session.body.action_scope_refs[action]).toEqual(expect.arrayContaining(["application:reference", "environment:reference"]));
  }
  test.info().annotations.push({ type: "owner-role-access", description: JSON.stringify({
    roles: session.body.console_roles, sections: session.body.visible_sections, actions: session.body.actions,
  }) });
  expect((await api(page, "/v1/execute/live?scope_ref=application%3Aunassigned")).status).toBe(403);
  for (const [route, heading, endpoint] of [
    ["/", "Assistant", "/v1/jobs"],
    ["/control", "Control profiles", "/v1/control/profiles?scope_ref=application%3Areference"],
    ["/build", "Build a system", "/v1/build/systems"],
    ["/execute", "Agent execution", "/v1/execute/deployment-reviews"],
    ["/dashboard", "Dashboards", "/v1/operations/dashboard?application_ref=application%3Areference&environment=environment%3Areference"],
    ["/fleet", "Dashboards", "/v1/execute/fleet"],
    ["/observability", "Observability", "/v1/operations/dashboard?application_ref=application%3Areference&environment=environment%3Areference"],
    ["/hitl", "Human review", "/v1/operations/hitl?application_ref=application%3Areference&environment=environment%3Areference"],
    ["/releases", "Releases", "/v1/releases"],
  ]) {
    await page.goto(route);
    await expect(page.getByRole("heading", { name: heading, exact: true })).toBeVisible();
    expect((await api(page, endpoint)).status).toBe(200);
    await expect(page.locator(".role-assignments").getByText("Administrator", { exact: true })).toBeVisible();
    await expect(page.locator(".role-assignments").getByText("Builder", { exact: true })).toBeVisible();
    await expect(page.locator(".role-assignments").getByText("Operator", { exact: true })).toBeVisible();
    if (route === "/control") {
      await page.getByRole("tab", { name: "Configure controls", exact: true }).click();
      await page.getByRole("button", { name: "Profile bindings and activation", exact: true }).click();
      await expect(page.getByRole("textbox", { name: "Identity configuration", exact: true })).toHaveValue(/identity_profile_ref/);
    } else if (route === "/build") {
      await page.getByRole("button", { name: "Compose", exact: true }).click();
      await expect(page.getByRole("textbox", { name: "Agents configuration", exact: true })).toHaveValue(/agent_ref/);
    } else if (route === "/execute") {
      await expect(page.getByRole("tab", { name: "Exact plan and approval", exact: true })).toHaveAttribute("aria-selected", "true");
      await page.getByRole("tab", { name: "Running", exact: true }).click();
      await expect(page.getByRole("tab", { name: "Running", exact: true })).toHaveAttribute("aria-selected", "true");
      await page.getByRole("tab", { name: "Exact plan and approval", exact: true }).click();
      await expect(page.getByRole("button", { name: "Prepare deployment", exact: true })).toBeVisible();
    } else if (route === "/fleet") {
      await expect(page).toHaveURL(/\/dashboard\?dashboard=fleet$/);
      await page.getByRole("button", { name: "Registered deployment inventory", exact: true }).click();
      await expect(page.getByRole("heading", { name: "Fleet health", exact: true })).toBeVisible();
      await expect(page.getByRole("table").last()).toBeVisible();
    } else if (route === "/releases") {
      await expect(page.getByRole("heading", { name: `AIGP ${releaseVersion}`, exact: true })).toBeVisible();
    }
    if (route === "/control" || route === "/build") {
      const editor = page.getByRole("textbox", {
        name: route === "/control" ? "Identity configuration" : "Agents configuration", exact: true,
      });
      const original = await editor.inputValue(), unfinished = "{unfinished live cabinet review";
      await editor.fill(unfinished);
      await page.getByRole("link", { name: "Governed configuration", exact: true }).click();
      const cabinet = page.locator(".harness-cabinet");
      await expect(cabinet.getByRole("heading", { name: "Configuration", level: 2, exact: true })).toBeVisible();
      expect(new URL(page.url()).pathname).toBe(route);
      for (const tab of ["Adoption", "Evidence", "Ownership"]) {
        await cabinet.getByRole("tab", { name: tab, exact: true }).click();
        await expect(cabinet.getByRole("tab", { name: tab, exact: true })).toHaveAttribute("aria-selected", "true");
      }
      await page.getByRole("button", { name: "Close capability details cabinet", exact: true }).click();
      await expect(editor).toHaveValue(unfinished);
      await editor.fill(original);
      test.info().annotations.push({ type: "harness-cabinet-edit-preservation", description: route });
    }
    for (const width of [1440, 320]) {
      await page.setViewportSize({ width, height: 950 });
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth),
        { message: `Owner ${route} at ${width}px` }).toBeLessThanOrEqual(1);
      const plane = route === "/" ? "overview" : route.slice(1);
      await page.screenshot({ path: resolve(process.env.AIGP_CONSOLE_TEST_REPORT!,
        `../owner-${plane}-${width === 1440 ? "desktop" : "mobile"}.png`), fullPage: true });
    }
  }
  await page.setViewportSize({ width: 1440, height: 950 });
  await page.goto("/onboarding");
  await expect(page.getByRole("heading", { name: "Application onboarding", exact: true })).toBeVisible();
  const binding = await api(page, "/v1/onboarding/applications/application%3Areference/environments/environment%3Areference");
  expect(binding.status).toBe(404);
  expect(binding.body.detail.code).toBe("resource_unavailable");
  await expect(page.getByText("Application environment is unavailable.", { exact: true })).toBeVisible();
  await page.goto("/temporal");
  await expect(page.getByRole("heading", { name: "Durable workflows", exact: true })).toBeVisible();
  const temporal = await api(page, "/v1/operations/temporal/services?application_ref=application%3Areference&environment=environment%3Areference");
  expect(temporal.status).toBe(200);
  expect(temporal.body).toEqual([]);
  await expect(page.getByText("No Temporal service is allocated to this workspace.", { exact: false })).toBeVisible();
  test.info().annotations.push({ type: "live-additive-workspace-access", description: JSON.stringify({
    required_actions: ["onboarding:read", "temporal:read"],
    exact_scope_refs: ["application:reference", "environment:reference"],
    onboarding_binding_status: binding.status, temporal_inventory_status: temporal.status,
    scope: "Real authorized new-workspace reads. The legacy reference has no admitted composite binding or allocated Temporal service.",
  }) });
  await page.goto("/");
  await expect(page.getByRole("navigation", { name: "AIGP destinations" }).getByRole("link")).toHaveCount(9);
  await expect(page.getByRole("button", { name: "Review unused entries", exact: true })).toHaveCount(0);
  await page.goto("/dashboard?dashboard=activities");
  await expect(page.getByRole("heading", { name: "Recent work and pending handoffs", exact: true })).toBeVisible();
});
