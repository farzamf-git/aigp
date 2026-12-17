// Hosted e2e: live scoped identity directory and SDK configuration Apply.
import { expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { api, login, test } from "./helpers";

test("live scoped identity directory and SDK configuration Apply persist reviewed intent with exact fences", async ({ page, browser }) => {
  await login(page, JSON.parse(readFileSync(process.env.AIGP_CONSOLE_ADMIN_CREDENTIALS_FILE!, "utf8")),
    true, "/control?view=configure&capability=gateway");
  const endpoint = "/v1/control/configurations?application_ref=application%3Areference";
  const before = await api(page, endpoint);
  expect(before.status).toBe(200);
  expect(before.cache_control).toContain("no-store");
  expect(before.body.entries).toHaveLength(29);
  expect(before.body.entries.reduce((sum: number, entry: any) => sum + entry.fields.length, 0)).toBe(432);
  const identity = before.body.identity;
  expect(identity.provider_kind).toBe("cognito");
  // "unavailable" means the directory is enabled but the Console's Cognito read failed: a deployment fault, not a test state.
  expect(identity.directory_status, identity.directory_reason).toBe("available");
  expect(identity.source).toBe("cognito-read-only-directory");
  // The stack outputs own the pool and client (built-in or shared verified_groups pool alike).
  const outputs = JSON.parse(readFileSync(process.env.AIGP_CONSOLE_OUTPUTS_FILE!, "utf8"));
  expect(identity.issuer).toBe(outputs.ConsoleAuthority);
  expect(identity.client_ids).toEqual([outputs.ConsoleClientId]);
  expect(identity.pool_configuration.Id).toBe(outputs.ConsoleUserPoolId);
  expect(identity.client_configurations[0].ClientId).toBe(identity.client_ids[0]);
  expect(identity.groups.length).toBeGreaterThan(0);
  expect(identity.groups.every((group: any) => group.scope_refs.includes("application:reference"))).toBe(true);
  expect(JSON.stringify(identity)).not.toMatch(/ClientSecret|"email"\s*:|"password"\s*:/i);
  const original = before.body.entries.find((entry: any) => entry.capability === "gateway");
  // Reference-scope reviewed inputs only. Apply cannot modify a provider gateway.
  const configuration = original.configuration ?? { enabled: false, target_requests_per_minute: 42 };
  const editor = page.getByRole("textbox", { name: "Gateway SDK configuration", exact: true });
  await expect(editor).toBeVisible();
  await editor.fill(JSON.stringify(configuration, null, 2));
  const sent = page.waitForRequest(request => request.method() === "PUT"
    && new URL(request.url()).pathname === "/v1/control/configurations/gateway");
  await page.getByRole("button", { name: "Apply gateway configuration", exact: true }).click();
  const request = await sent;
  expect(request.postDataJSON()).toEqual({
    expected_version: original.version,
    expected_governance_digest: before.body.governance_digest,
    configuration,
  });
  await expect(page.getByText("Configuration recorded for certification.", { exact: false })).toBeVisible();
  await page.reload();
  const after = await api(page, endpoint);
  const stored = after.body.entries.find((entry: any) => entry.capability === "gateway");
  expect(stored.version).toBe(original.version + 1);
  expect(stored.configuration).toEqual(expect.objectContaining(configuration));
  expect(stored.apply_status).toBe("recorded-for-certification");
  expect(after.body.configuration_digest).toMatch(/^sha256:[0-9a-f]{64}$/);
  expect((await api(page, "/v1/control/configurations/gateway?application_ref=application%3Areference",
    "PUT", request.postDataJSON())).status).toBe(409);
  expect((await api(page, "/v1/control/configurations?application_ref=application%3Aunassigned")).status).toBe(403);
  const context = await browser.newContext({ baseURL: process.env.AIGP_CONSOLE_URL });
  try {
    const builder = await context.newPage();
    await login(builder, JSON.parse(readFileSync(process.env.AIGP_CONSOLE_BUILDER_CREDENTIALS_FILE!, "utf8")),
      true, "/dashboard");
    await expect(builder.getByRole("heading", { name: "Choose a dashboard", exact: true })).toBeVisible();
    const restricted = await api(builder, endpoint);
    expect(restricted.status).toBe(200);
    expect(restricted.body.identity.provider_kind).toBe("restricted");
    expect(restricted.body.identity.groups).toEqual([]);
    expect(restricted.body.identity.issuer).toBeNull();
    expect((await api(builder, "/v1/control/configurations/gateway?application_ref=application%3Areference",
      "PUT", { expected_version: stored.version, expected_governance_digest: after.body.governance_digest, configuration })).status).toBe(403);
  } finally { await context.close(); }
  test.info().annotations.push({ type: "native-control-configuration", description: JSON.stringify({
    catalog_entries: 29, sdk_declared_fields: 432, directory_source: identity.source,
    groups: identity.groups.length, membership_counts: identity.groups.map((group: any) => ({
      group: group.group_ref, users: group.users.length, complete: group.membership_complete,
    })), stored_version: stored.version, configuration_digest: after.body.configuration_digest,
    effect: "Persisted reviewed certification intent; no provider configuration change.",
    stale_apply_status: 409, builder_apply_status: 403, foreign_scope_status: 403,
  }) });
});
