// Welcome and assistant e2e (mocked API): role-gated destinations, the assistant proposal flow and grouped navigation.
import { expect, test, type Page } from "@playwright/test";
import seed from "./seed.json" with { type: "json" };

// Strict controlled projections; these tests never invoke a model or AWS.
async function fixture(page: Page, role: "builder" | "observer" | "admin" | "operator" | "identity-admin" | "superuser" = "builder") {
  const calls: { path: string; method: string; body: any }[] = [];
  let fail = false;
  const actions = role === "builder" ? ["build:read", "build:edit", "build:test", "build:submit-ci", "build:nominate", "governance:read", "releases:read"]
    : role === "admin" ? ["control:read", "control:draft", "control:activate", "fleet:read", "releases:read"]
    : role === "operator" ? ["execute:read", "execute:prepare", "execute:approve", "temporal:read", "fleet:read", "releases:read"]
    : role === "identity-admin" ? ["identity:read", "settings:read"]
    : role === "superuser" ? ["*"]
    : ["fleet:read", "releases:read"];
  await page.route("**/v1/**", async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname;
    const body = request.postData() ? request.postDataJSON() : null;
    calls.push({ path, method: request.method(), body });
    let value: unknown;
    if (path === "/v1/session") value = { subject: `actor:${role}`, actions, scope_refs: ["application:reference", "environment:reference"], action_scope_refs: null,
      console_roles: [role], visible_sections: ["overview", "releases", ...(role === "builder" ? ["build"] : role === "admin" ? ["control", "fleet"] : role === "operator" ? ["execute", "fleet"] : ["fleet"])],
      hardening_profile: "demo" };
    else if (path === "/v1/scopes") value = seed.scopes;
    else if (path === "/v1/assistant/proposals") {
      if (fail) return route.fulfill({ status: 503, json: { detail: "Assistant unavailable. Ask again." } });
      value = { proposal_ref: "assistant-proposal:controlled", section: body.section, application_ref: body.application_ref,
        source: "guided", model_ref: null, summary: "Review registered choices before applying.", recommendations: ["Retain mandatory gates."],
        proposed_configuration: {}, configuration_format: "json", applies_automatically: false,
        can_apply: role !== "observer" && ["control", "build"].includes(body.section), required_action: role === "observer" ? "build:edit" : null,
        context_digest: "sha256:" + "a".repeat(64), observed_at: new Date().toISOString(), limitation: "Controlled registered-contract guidance." };
    } else if (path === "/v1/operations/dashboard") value = { observed_at: new Date().toISOString(), groups: [], fleet: [], health: [],
      cost_status: "unavailable", model_status: "unavailable", pending_reviews: 0 };
    else if (["/v1/jobs", "/v1/releases", "/v1/execute/fleet", "/v1/build/candidates"].includes(path)) value = [];
    else return route.fulfill({ status: 404, json: { detail: "Unknown controlled route" } });
    return route.fulfill({ json: value });
  });
  return { calls, setFailure: (value: boolean) => { fail = value; } };
}

test("Welcome destinations and direct routes respect assigned roles without privileged reads", async ({ page }) => {
  const { calls } = await fixture(page);
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Assistant", exact: true })).toBeVisible();
  const destinations = page.getByRole("navigation", { name: "AIGP destinations" });
  await expect(destinations.getByRole("link", { name: /^Build/ })).toBeVisible();
  await expect(destinations.getByRole("link", { name: /^Control/ })).toHaveCount(0);
  await expect(destinations.getByRole("link", { name: /^Execute/ })).toHaveCount(0);
  // Dashboards belong to the Observer persona: not on the Builder's start page (plan WP CON-2).
  await expect(destinations.getByRole("link", { name: /^Dashboards/ })).toHaveCount(0);
  await expect(destinations.getByRole("link", { name: /^Releases/ })).toBeVisible();
  await expect(page.getByText("Recent work and pending handoffs", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Review unused entries", exact: true })).toHaveCount(0);
  expect(calls.some(call => call.path === "/v1/jobs")).toBe(false);
  await page.goto("/control");
  await expect(page.getByRole("heading", { name: "Access restricted", exact: true })).toBeVisible();
  expect(calls.some(call => call.path.startsWith("/v1/control/"))).toBe(false);
});

test("Assistant sends only explicit scope and question, reveals proposal, and performs no apply", async ({ page }) => {
  const { calls } = await fixture(page);
  await page.goto("/");
  // The start page is the Assistant: no separate drawer on it.
  await expect(page.getByRole("button", { name: "AIGP assistant", exact: true })).toHaveCount(0);
  const cabinet = page.getByRole("region", { name: "AIGP assistant", exact: true });
  await expect(cabinet).toBeVisible();
  await expect(cabinet.getByRole("button", { name: "Ask assistant", exact: true })).toBeDisabled();
  const input = cabinet.getByRole("textbox", { name: "What would you like to set up?", exact: true });
  await input.fill("Keep mandatory checks and help me choose a runtime.");
  await cabinet.getByRole("button", { name: "Ask assistant", exact: true }).click();
  await expect(cabinet.getByText("Review registered choices before applying.", { exact: true })).toBeVisible();
  await expect(cabinet.getByText("Guided response", { exact: true })).toBeVisible();
  await cabinet.getByRole("button", { name: "Review proposed configuration", exact: true }).click();
  await expect(cabinet).toContainText("This response has not changed any resource.");
  expect(calls.filter(call => call.method !== "GET")).toEqual([{
    path: "/v1/assistant/proposals", method: "POST", body: {
      section: "welcome", application_ref: "application:reference", environment: "environment:reference",
      control_mode: "application",
      system_ref: null,
      control_capability: null,
      message: "Keep mandatory checks and help me choose a runtime.",
    },
  }]);
});

test("Assistant recovery and dashboard context preserve read-only observer authority", async ({ page }) => {
  const { calls, setFailure } = await fixture(page, "observer");
  await page.goto("/dashboard?dashboard=finops");
  await page.getByRole("button", { name: "AIGP assistant", exact: true }).click();
  await page.getByRole("textbox", { name: "What would you like to set up?", exact: true }).fill("Why is current cost unknown?");
  setFailure(true);
  await page.getByRole("button", { name: "Ask assistant", exact: true }).click();
  await expect(page.getByText("Assistant unavailable. Ask again.", { exact: true })).toBeVisible();
  setFailure(false);
  await page.getByRole("textbox", { name: "What would you like to set up?", exact: true }).fill("Explain the cost observation adapter.");
  await page.getByRole("button", { name: "Ask assistant", exact: true }).click();
  await expect(page.getByText("Review registered choices before applying.", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Review in Build", exact: true })).toHaveCount(0);
  expect(calls.filter(call => call.path === "/v1/assistant/proposals").every(call => call.body.section === "finops")).toBe(true);
  expect(calls.some(call => call.method !== "GET" && call.path !== "/v1/assistant/proposals")).toBe(false);
});


test("Grouped navigation exposes only assigned workspaces and Welcome has no operational feeds", async ({ page }) => {
  const { calls } = await fixture(page);
  await page.goto("/");
  const toggle = page.getByRole("button", { name: "Open navigation", exact: true });
  if ((page.viewportSize()?.width ?? 1280) < 688) await toggle.click(); // Cloudscape AppLayout collapses navigation below 688px
  const navigation = page.getByRole("navigation", { name: "AIGP workspaces", exact: true });
  await expect(navigation.getByRole("heading", { name: "Start", exact: true })).toBeVisible();
  await expect(navigation.getByRole("heading", { name: "Build", exact: true })).toBeVisible();
  await expect(navigation.getByRole("heading", { name: "Control", exact: true })).toHaveCount(0);
  await expect(navigation).toContainText("Scope: ");
  await expect(navigation.getByRole("link", { name: "Build", exact: true })).toBeVisible();
  await expect(navigation.getByRole("link", { name: "Control", exact: true })).toHaveCount(0);
  await expect(navigation.getByRole("link", { name: "Execute", exact: true })).toHaveCount(0);
  await expect(navigation.getByRole("link", { name: "Assistant", exact: true })).toHaveAttribute("aria-current", "page");
  await expect(navigation.getByRole("link", { name: "Dashboards", exact: true })).toHaveCount(0);
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { name: "Choose a dashboard", exact: true })).toBeVisible();
  await expect(page.getByRole("tab")).toHaveCount(0);
  await expect(page.getByLabel("Fleet observation summary", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Activities", exact: false })).toBeVisible();
  expect(calls.some(call => ["/v1/jobs", "/v1/operations/dashboard", "/v1/enterprise/retention"].includes(call.path))).toBe(false);
});

// Plan WP CON-2: each persona's left menu lists only its own sections, grouped under the owning persona (B0 shell);
// the super user sees every group. Screenshots are the per-persona evidence.
const ownerMenu = ["Users", "Personas and spokes", "Identity providers", "Settings"];
const controlMenu = ["Control", "Controller overview", "Universal controls", "Spoke controls", "Registry", "Candidate reviews"];
for (const [role, groups, menu] of [
  ["identity-admin", ["Start", "Owner (platform)"], ["Assistant", ...ownerMenu]],
  ["admin", ["Start", "Control"], ["Assistant", ...controlMenu]],
  ["builder", ["Start", "Build"], ["Assistant", "Onboard a build", "Build", "Releases"]],
  ["operator", ["Start", "Execute"], ["Assistant", "Dashboards", "Execute", "Durable workflows", "Platform view", "Observability", "Human review"]],
  ["superuser", ["Start", "Owner (platform)", "Control", "Build", "Execute"], ["Assistant", ...ownerMenu, ...controlMenu, "Blueprint catalogue",
    "Onboard a build", "Build", "Releases", "Dashboards", "Application onboarding", "Execute", "Durable workflows", "Platform view", "Observability", "Human review"]],
] as const) {
  test(`${role} sees only its persona menu, the demo profile banner and no internal wording`, async ({ page }, testInfo) => {
    await fixture(page, role);
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "Assistant", exact: true })).toBeVisible();
    await expect(page.getByLabel("Active profile", { exact: true })).toContainText("Demo profile");
    await page.getByLabel("Active profile", { exact: true }).getByRole("button", { name: "Why?", exact: true }).click();
    await expect(page.getByRole("dialog")).toContainText("Security checks do not change between profiles.");
    await expect(page.getByRole("dialog").getByRole("link", { name: "See the profile values in Settings", exact: true })).toHaveCount(role === "identity-admin" || role === "superuser" ? 1 : 0);
    if (role === "superuser") await page.screenshot({ path: testInfo.outputPath("profile-why.png") });
    await page.keyboard.press("Escape");
    const toggle = page.getByRole("button", { name: "Open navigation", exact: true });
    if ((page.viewportSize()?.width ?? 1280) < 688) await toggle.click(); // Cloudscape AppLayout collapses navigation below 688px
    const navigation = page.getByRole("navigation", { name: "AIGP workspaces", exact: true });
    await expect(navigation.getByRole("heading", { level: 2 })).toHaveText([...groups]);
    await expect(navigation.getByRole("listitem").getByRole("link")).toHaveText([...menu]);
    expect(await page.locator("body").innerText()).not.toMatch(/(?<![\w-])harness(es)?(?![\w-])/i);
    await expect(page.locator(".role-assignments strong")).toHaveText(role === "superuser" ? ["Owner (platform)", "Control", "Build", "Execute", "Super user"] : [groups[1]]);
    // The panel is viewport-tall and scrolls on its own, so a full-page screenshot shows only one panel-height of it:
    // scroll it to the end and prove the last item comes into view.
    const last = navigation.getByRole("listitem").getByRole("link").last();
    await last.scrollIntoViewIfNeeded();
    await expect(last).toBeInViewport();
    await page.screenshot({ path: testInfo.outputPath(`persona-menu-${role}-end.png`) });
    await page.screenshot({ path: testInfo.outputPath(`persona-menu-${role}.png`), fullPage: true });
  });
}
