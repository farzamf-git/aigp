// Shared helpers for the hosted Playwright specs: the release version, sign-in, a payload audit fixture and a signed-in API call.
import { test as base, expect, type Page } from "@playwright/test";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { randomUUID } from "node:crypto";
const releaseManifest = readFileSync(new URL("../../../../blueprints/release/version.toml", import.meta.url), "utf8");
// version.toml is the one owner; the live Console publishes this same value, which the specs assert in the UI.
const parsedVersion = /^version\s*=\s*"([^"]+)"\s*$/m.exec(releaseManifest)?.[1];
if (!parsedVersion) throw new Error("blueprints/release/version.toml has no version.");
// The release version the live Console must show.
export const releaseVersion: string = parsedVersion;
const exchanges: any[] = [];
let capturePage: ((page: Page) => void) | undefined;
// Record this page's /v1 exchanges in the running test's payload audit (popups and second pages).
export function attachPayloadPage(page: Page) { capturePage?.(page); }
// Playwright test with an automatic payload audit: every /v1 exchange of the test is written to its output folder.
export const test = base.extend<{ payloadAudit: void }>({
  payloadAudit: [async ({ page }, use, info) => {
    exchanges.length = 0;
    const pending: Promise<void>[] = [];
    const capture = (response: import("@playwright/test").Response) => {
      const url = new URL(response.url());
      if (!url.pathname.startsWith("/v1/")) return;
      pending.push((async () => {
        const request = response.request();
        let body: unknown = null;
        try { body = request.postDataJSON(); } catch { /* No JSON body on reads. */ }
        // These public response headers are already available. Waiting for
        // extra protocol headers can stall teardown when sign-out aborts a poll.
        const headers = response.headers();
        // A canceled poll can leave body retrieval pending even after its page
        // closes. Keep the audit bounded and record missing bodies explicitly.
        let timer: ReturnType<typeof setTimeout> | undefined;
        const output = await Promise.race([
          response.text().then(text => {
            try { return JSON.parse(text); } catch { return text; }
          }).catch(() => "Unavailable: response body could not be read"),
          new Promise<string>(resolve => {
            timer = setTimeout(() => resolve("Unavailable: response body capture timed out"), 3000);
          }),
        ]).finally(() => clearTimeout(timer));
        exchanges.push({ channel: "browser", method: request.method(), path: url.pathname + url.search,
          request: body, idempotency_key: request.headers()["idempotency-key"] ?? null,
          status: response.status(), cache_control: headers["cache-control"] ?? null, response: output });
      })());
    };
    const pages = new Set<Page>();
    capturePage = additional => {
      if (pages.has(additional)) return;
      pages.add(additional);
      additional.on("response", capture);
    };
    attachPayloadPage(page);
    await use();
    for (const captured of pages) captured.off("response", capture);
    capturePage = undefined;
    await Promise.allSettled(pending);
    if (process.env.AIGP_CONSOLE_PAYLOAD_DIRECTORY) {
      const directory = resolve(process.env.AIGP_CONSOLE_PAYLOAD_DIRECTORY);
      mkdirSync(directory, { recursive: true });
      writeFileSync(resolve(directory, info.title.replace(/[^a-z0-9]/gi, "-").slice(0, 140) + ".json"),
        JSON.stringify({ title: info.title, status: info.status,
          scope: "Only Console API exchanges. No OAuth responses, passwords, cookies or authorization headers are recorded.",
          exchanges }, null, 2) + "\n");
    }
  }, { auto: true }],
});
const credentials = JSON.parse(readFileSync(process.env.AIGP_CONSOLE_CREDENTIALS_FILE!, "utf8"));
if (!credentials.username || !credentials.password) throw new Error("Missing hosted owner credentials.");
// Shared-pool groups can grant several scopes; the specs exercise application:reference, so seed it
// once per tab as a prior user choice. A user without that scope falls back to the Console default.
const referenceScope = "application:reference";
// verified_groups: the shared Cognito pool, where hosted users are single-group accounts.
export const sharedPool: boolean = JSON.parse(readFileSync(process.env.AIGP_CONSOLE_OUTPUTS_FILE!, "utf8")).ConsoleProvisioningMode === "verified_groups";
// Sign in through the hosted login page and wait for the shell; hasScopes=false checks the no-scope refusal instead.
export async function login(page: Page, user = credentials, hasScopes = true, path = "/") {
  attachPayloadPage(page);
  if (hasScopes) await page.addInitScript(scope => {
    if (!sessionStorage.getItem("aigp.console.scope")) sessionStorage.setItem("aigp.console.scope", scope);
  }, referenceScope);
  await page.goto(path);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.locator('input[name="username"]:visible').fill(user.username);
  await page.locator('input[name="password"]:visible').fill(user.password);
  await page.locator('input[name="signInSubmitButton"]:visible, button[type="submit"]:visible').first().click();
  // Dashboards hide the scope picker by design; the account menu marks a completed sign-in on every route.
  await expect(page.getByRole("button", { name: /^Account menu / })).toBeVisible({ timeout: 60_000 });
  const selector = page.getByRole("button", { name: /^Authorized scope/ });
  if (!new URL(page.url()).pathname.startsWith("/dashboard")) await expect(selector).toBeVisible({ timeout: 60_000 });
  if (!hasScopes) {
    const scopes = await api(page, "/v1/scopes");
    expect(scopes.status).toBe(200);
    expect(scopes.body).toEqual([]);
    await expect(selector).toContainText("Select an application");
    if (path === "/") {
      // Welcome is intentionally unscoped; the scoped guard must deny access.
      await expect(page.getByRole("heading", { name: "Assistant", exact: true })).toBeVisible();
      await expect(page.getByRole("navigation", { name: "AIGP destinations" }).getByRole("link")).toHaveCount(0);
      await page.goto("/execute");
    }
    await expect(page.getByText("No authorized scopes are assigned.", { exact: false })).toBeVisible({ timeout: 60_000 });
  }
}
// Pick one Cloudscape select option by its visible name and wait for the popup to close.
export async function chooseOption(page: Page, label: string | RegExp, name: string) {
  const trigger = page.getByRole("button", { name: label });
  await trigger.click();
  // Cloudscape includes descriptions in an option's accessible name.
  const option = page.getByRole("option").filter({ has: page.getByText(name, { exact: true }) });
  await expect(option).toHaveCount(1);
  await option.scrollIntoViewIfNeeded();
  const popup = page.locator('[data-open="true"]').filter({ has: option });
  await expect.poll(() => popup.evaluate(element => element.getAnimations({ subtree: true })
    .filter(animation => animation.pending || animation.playState === "running").length)).toBe(0);
  await option.click();
  await expect(trigger).toHaveAttribute("aria-expanded", "false");
  await expect(option).not.toBeVisible();
}
// Call a /v1 route with the page's OIDC token and record the exchange in the payload audit.
export async function api(page: Page, path: string, method = "GET", body?: unknown, tokenKind = "access_token", idempotencyKey: string = randomUUID()) {
  const result = await page.evaluate(async ({ path, method, body, tokenKind, idempotencyKey }) => {
    const key = Object.keys(sessionStorage).find(key => key.startsWith("oidc.user:"));
    if (!key) throw new Error("OIDC session is absent");
    const user = JSON.parse(sessionStorage.getItem(key)!);
    const response = await fetch(path, { method, headers: { Authorization: `Bearer ${user[tokenKind]}`, "Content-Type": "application/json", "Idempotency-Key": idempotencyKey }, body: body ? JSON.stringify(body) : undefined });
    return { status: response.status, cache_control: response.headers.get("cache-control"),
      body: response.headers.get("content-type")?.includes("application/json") ? await response.json() : await response.text() };
  }, { path, method, body, tokenKind, idempotencyKey });
  exchanges.push({ channel: "helper", method, path, request: body ?? null,
    idempotency_key: idempotencyKey, status: result.status, cache_control: result.cache_control, response: result.body });
  return result;
}
// Tag the running test with the UI check ids it covers.
export function check(...ids: string[]) { for (const id of ids) test.info().annotations.push({ type: "ui-check", description: id }); }
