// Unit tests for the Universal controls model: tabs, edit checks and change detection.
import { describe, expect, it } from "vitest";
import type { ControlProfile } from "./api";
import type * as Wire from "./contracts.generated";
import { UNIVERSAL_TABS, arnFormatValid, contentValue, rows, tabEdit, tabValue } from "./universalControlsModel";
// The account is built, not written (value-owners account-literals): a placeholder, never a real account.
const account = "1".repeat(12);

const active = { profile_id: "control:hub", version: 1, identity_profile_ref: "identity:strict@1", policy_profile_refs: ["policy:a@1"], mode: "enforce" } as unknown as ControlProfile;
const entry = { capability: "identity", version: 2, configuration: { issuer: "https://issuer" }, fields: [{ name: "issuer", label: "Issuer", type: "string", required: true, enum_values: [] }],
  configuration_schema: { properties: { issuer: { type: "string" } } }, schema_name: "BaseOidcAuthConfig" } as unknown as Wire.ControlConfigurationEntry;
const identity = UNIVERSAL_TABS.find(item => item.id === "identity")!, policies = UNIVERSAL_TABS.find(item => item.id === "policies")!;

describe("Universal controls typed tabs", () => {
  it("lists the prototype's sixteen controls", () => expect(UNIVERSAL_TABS).toHaveLength(16));
  it("says which part of the edited value changed", () => {
    const current = tabValue(identity, active, [entry]);
    expect(tabEdit(JSON.stringify({ ...current, profile: { identity_profile_ref: "identity:stricter@2" } }), identity, current, [entry])).toMatchObject({ profileChanged: true, configurations: [], error: "" });
    expect(tabEdit(JSON.stringify({ ...current, configuration: { identity: { issuer: "https://other" } } }), identity, current, [entry])).toMatchObject({ profileChanged: false, configurations: ["identity"] });
  });
  it("refuses fields outside the tab, bad modes and schema violations", () => {
    const current = tabValue(identity, active, [entry]);
    expect(tabEdit(JSON.stringify({ ...current, profile: { mode: "log_only" } }), identity, current, [entry]).value).toBeUndefined();
    expect(tabEdit(JSON.stringify({ ...current, configuration: { identity: { issuer: 3 } } }), identity, current, [entry]).error).toContain("configuration.identity");
    const policy = tabValue(policies, active, []);
    expect(tabEdit(JSON.stringify({ ...policy, profile: { ...policy.profile, mode: "off" } }), policies, policy, []).error).toContain("mode");
    expect(tabEdit("{", identity, current, [entry]).error).toContain("Invalid JSON");
  });
  it("checks ARN format only and flattens nested values", () => {
    expect(arnFormatValid(`arn:aws:kms:us-west-2:${account}:alias/control-signing`)).toBe(true);
    expect(arnFormatValid("arn:aws:kms:us-west-2:1234:alias/x")).toBe(false);
    expect(rows({ a: { b: 1 }, c: [{ d: 2 }] }).map(item => item.path)).toEqual(["a.b", "c[0].d"]);
  });
});

describe("Policy Drafting Apply", () => {
  it("maps profile fields and owner capabilities and lists the rest", async () => {
    const { applyProposal } = await import("./universalControlsModel");
    const current = tabValue(policies, active, []);
    expect(applyProposal(policies, current, { mode: "log_only", disburse: true })).toEqual({ value: { profile: { policy_profile_refs: ["policy:a@1"], mode: "log_only" }, configuration: {} }, unmapped: ["disburse"] });
    expect(applyProposal(identity, tabValue(identity, active, [entry]), { configuration: { identity: { issuer: "https://x" } } }).value.configuration).toEqual({ identity: { issuer: "https://x" } });
  });
});

describe("published bundle content", () => {
  it("reads only the tab's bundle and catalog fields, and nothing without content", () => {
    const tools = UNIVERSAL_TABS.find(item => item.id === "tools")!;
    const content = { head: {}, bundle: { catalog_arns: [`arn:aws:lambda:us-west-2:${account}:function:t`] }, catalog: { tools: [{ name: "t" }] } } as unknown as Wire.BundleContent;
    expect(contentValue(tools, content)).toEqual({ "catalog.tools": [{ name: "t" }], "bundle.catalog_arns": [`arn:aws:lambda:us-west-2:${account}:function:t`] });
    expect(contentValue(tools, { ...content, catalog: null })).toEqual({ "catalog.tools": null, "bundle.catalog_arns": content.bundle.catalog_arns });
    expect(contentValue(tools, null)).toBeNull();
  });
});
