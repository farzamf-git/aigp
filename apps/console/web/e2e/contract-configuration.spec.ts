/** Controlled authoring protocol/UI checks; no native application/provider acceptance. */
import { createHash } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { platformCatalog } from "../src/platformCatalog";
import { capabilityClosure, definitionForSchemas, emptyContract } from "../src/contractConfigurationModel";

const app = "application:authoring", env = "environment:authoring", scope = "scope:authoring";
const digest = "sha256:" + "a".repeat(64);
const prefix = `/v1/onboarding/applications/${app}/environments/${env}`;
type Call = { path: string; method: string; body: any; key?: string };

async function choose(page: Page, label: string, option: string) {
  await page.getByRole("button", { name: new RegExp(`^${label}(?: |$)`) }).click();
  const escaped = option.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const item = page.getByRole("option", { name: new RegExp(`^${escaped}(?:\\s|$)`) });
  await expect(item).toBeVisible();
  const popup = page.locator('[data-open="true"]').filter({ has: item });
  if (await popup.count()) await expect.poll(() => popup.evaluate(element => element.getAnimations({ subtree: true })
    .filter(animation => animation.pending || animation.playState === "running").length)).toBe(0);
  await item.click();
  await page.keyboard.press("Escape");
}

async function fixture(page: Page, { readonly = false, unavailable = false, artifactTamper = false } = {}) {
  const calls: Call[] = [], unknown: string[] = [], errors: string[] = [];
  const now = new Date().toISOString();
  const head = (ref: string, revision = 1) => ({
    schema_version: "aigp.onboarding.v1", ref, scope_ref: scope, revision,
    created_at: now, updated_at: now, created_by_ref: "principal:controlled", updated_by_ref: "principal:controlled",
  });
  const schema = (owner: string, mode = "configuration", ref = `schema:${owner}`) => ({
    owner, schema_ref: ref, distribution: "controlled-owner-fixture", version: "0.3.0",
    schema_name: owner === "input" ? "ApprovedInput" : owner === "output" ? "ApprovedOutput" : `${owner}Config`,
    schema_digest: digest, source_subject_ref: "source:approved", source_path: "controlled/export.py", schema_artifact_ref: "artifact:schema",
    schema_definition: { type: "object", additionalProperties: false, properties: owner === "gateway"
      ? { target_requests_per_minute: { type: "number", title: "Target requests per minute" }, enabled: { type: "boolean" } }
      : owner === "input" || owner === "output" ? { request_ref: { type: "string" } } : {} },
    schema_mode: mode, supported_features: [], field_classifications: {}, inventory_revision: 1,
  });
  // Minimal view fixtures use real owner IDs/field names; they are not SDK schema certification.
  const schemas = [...new Set([...platformCatalog.map(item => item.name), "core", "testing"])].map(owner => schema(owner));
  const capabilities = capabilityClosure(["gateway"], schemas.map(item => item.owner));
  const input = schema("input", "validation"), output = schema("output", "serialization");
  const sourceManifest = {
    application_ref: app, environment: env, scope_ref: scope, source_subject_ref: "source:approved", sdk_release_ref: "release:aigp@0.3.0",
    schemas: [input, output, schema("settings")], validators: [{ validator_ref: "validator:approved", input_schema_ref: input.schema_ref,
      output_schema_ref: output.schema_ref, validator_digest: digest, runtime_validation_mode: "bound_interface" }],
    owner_mappings: [{ owner: "contracts", consumer_ref: "consumer:approved", validator_ref: "validator:approved" }],
    source_binding: { repository_ref: "repository:approved", revision: "controlled-commit", source_policy_ref: "source-policy:approved" },
    installed_package_digests: { runtime: digest }, required_gate_refs: ["gate:actual-consumer"],
  };
  const sourceRecord = { ...head("source-inventory:approved"), manifest_ref: "manifest:approved",
    source_subject_ref: "source:approved", sdk_release_ref: "release:aigp@0.3.0", inventory_revision: 1,
    schema_refs: [input.schema_ref, output.schema_ref], validator_refs: ["validator:approved"] };
  let configuration = { ...head("configuration-draft:approved", 4), values: {
    selected_capabilities: capabilities, owner_schema_refs: Object.fromEntries(capabilities.map(owner => [owner, `schema:${owner}`])),
    application_values: {}, target_binding_ref: "target:approved", contract_refs: [], output_slot_refs: [], secret_policy_refs: [],
  } };
  let contract = { ...head("contract-draft:approved", 3), values: definitionForSchemas({
    ...emptyContract(), contract_id: "approved.operation", input_schema_ref: input.schema_ref, output_schema_ref: output.schema_ref,
    validator_refs: ["validator:approved"], consumer_refs: ["consumer:approved"],
    definition: { ...emptyContract().definition, name: "approved.operation", semantic_operation: "approved.operation", summary: "Approved operation", description: "Approved boundary." },
  }, input as any, output as any) };
  const artifactContent = '{"review":"exact controlled generated artifact"}\n';
  const artifact = { filename: "effective-configuration.json", artifact_ref: "artifact:generated",
    media_type: "application/json", size_bytes: Buffer.byteLength(artifactContent),
    digest: "sha256:" + createHash("sha256").update(artifactContent).digest("hex") };
  page.on("pageerror", failure => errors.push(failure.message));
  const actions = ["onboarding:read", "configuration:read", "contracts:read",
    ...(!readonly ? ["onboarding:draft", "onboarding:validate", "configuration:draft", "configuration:compile", "contracts:draft"] : [])];
  await page.route("**/v1/**", async route => {
    const request = route.request(), path = decodeURIComponent(new URL(request.url()).pathname);
    const body = request.postData() ? request.postDataJSON() : null;
    calls.push({ path, method: request.method(), body, key: request.headers()["idempotency-key"] });
    let result: any;
    if (path === "/v1/session") result = { subject: "principal:controlled", actions, scope_refs: [scope], console_roles: [readonly ? "monitor" : "builder"],
      action_scope_refs: Object.fromEntries(actions.map(action => [action, [scope]])), visible_sections: ["overview", "onboarding"] };
    else if (path === "/v1/scopes") result = [{ safe_ref: scope, scope_type: "application", display_name: "Controlled authoring",
      security_domain_ref: "security-domain:controlled", environment: env, application_ref: app, environment_ref: env }];
    else if (path === prefix) result = {
      binding: { ...head("binding:controlled"), application_ref: app, environment: env,
        platform_baseline_ref: "baseline:platform", platform_baseline_version: 1, platform_baseline_digest: digest,
        application_baseline_ref: "baseline:application", application_baseline_digest: digest, service_allocations: [] },
      admission: { ...head("admission:controlled"), state: "quarantined" }, ordinary_traffic_verified: false,
    };
    else if (path.endsWith("/drafts")) result = { items: [], next_cursor: null };
    else if (path.endsWith("/schema-inventory")) result = { schemas };
    else if (path.endsWith("/configuration/authoring-choices")) result = {
      application_ref: app, environment: env, scope_ref: scope, adapter_status: unavailable ? "application_adapter_unconfigured" : "configured",
      installed_owner_schemas: schemas, approved_application_schemas: unavailable ? [] : sourceManifest.schemas,
      rule_sets: unavailable ? [] : [{ capability: "gateway", owner_schema_ref: "schema:gateway", adopter_schema_ref: "schema:settings",
        revision: 1, publication_digest: digest, rules: [{ pointer: "/target_requests_per_minute", operation: "maximum", effect: "recertify" }] }],
      parent_profiles: unavailable ? [] : [{ ref: "parent:gateway", label: "Gateway baseline", owner: "gateway",
        schema_ref: "schema:gateway", revision: 2, digest, values: { target_requests_per_minute: 600, enabled: true } }],
      source_choices: unavailable ? [] : [{ ref: "source:approved", label: "Approved source", revision: 1, digest }],
      target_choices: unavailable ? [] : [{ ref: "target:approved", label: "Approved target", revision: 2, digest }],
      required_inputs: unavailable ? ["approved_target_binding", "published_owner_rules"] : [],
    };
    else if (path.endsWith("/source-model-inventories")) result = { items: unavailable ? [] : [sourceRecord], next_cursor: null };
    else if (path.endsWith("/source-model-inventories/source-inventory:approved")) result = sourceManifest;
    else if (path.endsWith("/contract-drafts") && request.method() === "GET") result = { items: [contract], next_cursor: null };
    else if (path.endsWith("/configuration-drafts") && request.method() === "GET") result = { items: [configuration], next_cursor: null };
    else if (path.endsWith("/configuration-drafts/configuration-draft:approved") && request.method() === "PUT") {
      expect(body.subject_ref).toBe(configuration.ref); expect(body.expected_revision).toBe(configuration.revision);
      configuration = { ...configuration, revision: configuration.revision + 1, values: body.payload }; result = configuration;
    } else if (path.endsWith("/configuration-drafts/configuration-draft:approved")) result = configuration;
    else if (path.endsWith("/configuration-drafts/configuration-draft:approved/compile")) result = {
      ...head("compilation:approved"), input_digest: digest, draft_ref: configuration.ref, draft_revision: configuration.revision,
      status: "ready_for_certification", blockers: [], artifact_manifest: [artifact], source_subject_ref: "source:approved",
      sdk_release_ref: "release:aigp@0.3.0", selected_capabilities: capabilities, provenance: [], unresolved_slots: [],
    };
    else if (path.endsWith("/contract-drafts/contract-draft:approved") && request.method() === "PUT") {
      expect(body.subject_ref).toBe(contract.ref); expect(body.expected_revision).toBe(contract.revision);
      contract = { ...contract, revision: contract.revision + 1, values: body.payload }; result = contract;
    } else if (path.endsWith("/contract-drafts/contract-draft:approved")) result = contract;
    else if (path.endsWith("/contract-drafts/contract-draft:approved/validate")) result = {
      ...head("validation:approved"), draft_ref: contract.ref, draft_revision: contract.revision,
      schema_valid: true, publication_ready: false, compatibility: [], consumer_baseline_refs: [],
    };
    else if (path.endsWith("/artifacts/artifact:generated")) return route.fulfill({ status: 200,
      contentType: "application/json", body: artifactTamper ? artifactContent.replace("exact", "wrong") : artifactContent });
    else { unknown.push(`${request.method()} ${path}`); return route.fulfill({ status: 500, json: { detail: "Unexpected controlled route" } }); }
    await route.fulfill({ status: 200, json: result });
  });
  return { calls, unknown, errors };
}
async function open(page: Page) {
  await page.goto("/onboarding");
  await page.getByRole("tab", { name: "Contracts and configuration", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Visual configuration", exact: true })).toBeVisible();
}
async function accessible(page: Page) {
  const violations = (await new AxeBuilder({ page }).analyze()).violations
    .filter(item => ["critical", "serious"].includes(item.impact ?? ""))
    .map(item => ({ id: item.id, impact: item.impact, elements: item.nodes.map(node => node.html) }));
  expect(violations).toEqual([]);
}

test("Builder visual override saves exact revision, compiles persisted source/readset and verifies generated bytes", async ({ page }) => {
  const state = await fixture(page);
  await open(page);
  await page.getByRole("button", { name: "configuration-draft:approved", exact: true }).click();
  await choose(page, "Configure capability", "Gateway");
  await choose(page, "Inherited parent profiles", "Gateway baseline");
  await choose(page, "Approved compilation source", "Approved source");
  const limit = page.getByRole("spinbutton", { name: "Target requests per minute", exact: true });
  await expect(limit).toBeEnabled(); await limit.fill("500");
  await expect(page.getByRole("button", { name: "Compile saved configuration", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Apply configuration draft changes", exact: true }).click();
  await expect(page.getByText(/Configuration draft saved/)).toBeVisible();
  const saved = state.calls.find(item => item.method === "PUT")!;
  expect(saved.body.expected_revision).toBe(4); expect(saved.body.subject_ref).toBe("configuration-draft:approved");
  expect(saved.body.payload.application_values).toEqual({ gateway: { target_requests_per_minute: 500 } }); expect(saved.key).toBeTruthy();
  await page.getByRole("button", { name: "Compile saved configuration", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Generated bundle and lineage", exact: true })).toBeVisible();
  const compiled = state.calls.find(item => item.path.endsWith("/compile"))!;
  expect(compiled.body).toMatchObject({ expected_revision: 5, subject_ref: "configuration-draft:approved", payload: {
    source_subject_ref: "source:approved", target_binding_ref: "target:approved", parent_read_set_refs: ["parent:gateway"],
  } });
  await page.getByRole("button", { name: "Inspect effective-configuration.json", exact: true }).click();
  await expect(page.getByText("Exact bytes verified", { exact: true })).toBeVisible();
  await expect(page.getByText(/No generated code is executed|no generated code is executed/)).toBeVisible();
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
  await accessible(page);
});

test("Contract editing retains approved schemas, source SDK and exact CAS; validation does not publish", async ({ page }) => {
  const state = await fixture(page);
  await open(page);
  await page.getByRole("tab", { name: "Contract studio", exact: true }).click();
  await page.getByRole("button", { name: "approved.operation@v1", exact: true }).click();
  await expect(page.getByText("SDK release:aigp@0.3.0", { exact: true })).toBeVisible();
  await page.getByRole("textbox", { name: "Contract summary", exact: true }).fill("Reviewed description");
  await expect(page.getByRole("button", { name: "Validate saved contract", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Apply contract draft changes", exact: true }).click();
  await expect(page.getByText(/Contract draft saved/)).toBeVisible();
  const saved = state.calls.find(item => item.method === "PUT")!;
  expect(saved.body.expected_revision).toBe(3); expect(saved.body.payload.validator_refs).toEqual(["validator:approved"]);
  expect(saved.body.payload.input_schema_ref).toBe("schema:input"); expect(saved.body.payload.output_schema_ref).toBe("schema:output");
  await page.getByRole("button", { name: "Validate saved contract", exact: true }).click();
  await expect(page.getByText("Publication not approved", { exact: true })).toBeVisible();
  expect(state.calls.find(item => item.path.endsWith("/validate"))!.body).toMatchObject({
    expected_revision: 4, subject_ref: "contract-draft:approved", payload: { consumer_baseline_refs: [] },
  });
  expect(state.calls.some(item => item.path.endsWith("/plans") || item.path.endsWith("/apply"))).toBe(false);
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
  await accessible(page);
});

test("Generated artifacts with changed bytes are rejected before display", async ({ page }) => {
  const state = await fixture(page, { artifactTamper: true });
  await open(page);
  await page.getByRole("button", { name: "configuration-draft:approved", exact: true }).click();
  await choose(page, "Inherited parent profiles", "Gateway baseline");
  await choose(page, "Approved compilation source", "Approved source");
  await page.getByRole("button", { name: "Compile saved configuration", exact: true }).click();
  await page.getByRole("button", { name: "Inspect effective-configuration.json", exact: true }).click();
  await expect(page.getByText("The generated artifact differs from its reviewed digest.", { exact: true })).toBeVisible();
  await expect(page.getByText("Exact bytes verified", { exact: true })).toHaveCount(0);
  await expect(page.getByText(/wrong controlled generated artifact/)).toHaveCount(0);
  expect(state.calls.filter(item => item.method !== "GET").map(item => item.path)).toEqual([
    `${prefix}/configuration-drafts/configuration-draft:approved/compile`,
  ]);
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
});

test("Unavailable source/control choices and invalid JSON never create fabricated plans or weakened bindings", async ({ page }) => {
  const state = await fixture(page, { unavailable: true });
  await open(page);
  await expect(page.getByText("Application authoring adapter is unavailable", { exact: true })).toBeVisible();
  await expect(page.getByText(/No approved application source inventory/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Save configuration draft", exact: true })).toBeDisabled();
  const editor = page.getByRole("textbox", { name: "Editable configuration draft", exact: true });
  await editor.fill('{"target_binding_ref":"one","target_binding_ref":"two"}');
  await expect(editor).toBeFocused();
  await expect(page.getByRole("tabpanel", { name: "Configuration studio", exact: true })
    .getByText(/Duplicate JSON object key/)).toBeVisible();
  await page.getByRole("tab", { name: "Contract studio", exact: true }).click();
  await expect(page.getByRole("button", { name: "Save contract draft", exact: true })).toBeDisabled();
  expect(state.calls.filter(item => item.method !== "GET")).toEqual([]);
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
});

test("Monitor can inspect inherited parent configuration but cannot save, compile or validate", async ({ page }) => {
  const state = await fixture(page, { readonly: true });
  await open(page);
  await page.getByRole("button", { name: "configuration-draft:approved", exact: true }).click();
  await choose(page, "Configure capability", "Gateway");
  await choose(page, "Inherited parent profiles", "Gateway baseline");
  await expect(page.getByRole("spinbutton", { name: "Target requests per minute", exact: true })).toHaveValue("600");
  await expect(page.getByRole("spinbutton", { name: "Target requests per minute", exact: true })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Apply configuration draft changes", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Compile saved configuration", exact: true })).toHaveCount(0);
  await page.getByRole("tab", { name: "Contract studio", exact: true }).click();
  await expect(page.getByRole("button", { name: "Save contract draft", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Validate saved contract", exact: true })).toHaveCount(0);
  expect(state.calls.filter(item => item.method !== "GET")).toEqual([]);
  expect(state.unknown).toEqual([]); expect(state.errors).toEqual([]);
});
