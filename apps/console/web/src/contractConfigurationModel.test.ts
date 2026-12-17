import { describe, expect, it } from "vitest";
import type * as Wire from "./contracts.generated";
import {
  capabilityClosure, configurationIntentError, contractIntentError, definitionForSchemas, emptyConfiguration,
  emptyContract, ownerFieldRules, parseConfigurationIntent, parseContractIntent, sameAuthoringIntent, schemaParameters,
} from "./contractConfigurationModel";

const digest = "sha256:" + "a".repeat(64);
function schema(ref: string, owner: string, mode: Wire.SchemaDescriptor["schema_mode"] = "configuration"): Wire.SchemaDescriptor {
  return {
    schema_ref: ref, owner, distribution: "controlled-installed-sdk", version: "0.3.0", schema_name: `${owner}Settings`,
    schema_digest: digest, source_subject_ref: "source:controlled", source_path: "controlled/settings.py",
    schema_artifact_ref: "artifact:controlled", schema_definition: {
      type: "object", additionalProperties: false, properties: { limit: { type: "integer", title: "Limit" } },
    }, schema_mode: mode, supported_features: [], field_classifications: {}, inventory_revision: 1,
  };
}
function choices(): Wire.ConfigurationAuthoringChoices {
  return {
    application_ref: "application:controlled", environment: "environment:controlled", scope_ref: "scope:controlled",
    adapter_status: "configured", approved_application_schemas: [], required_inputs: [],
    installed_owner_schemas: [schema("schema:contracts", "contracts"), schema("schema:config", "config"), schema("schema:finops", "finops")],
    rule_sets: [{ capability: "finops", owner_schema_ref: "schema:finops", adopter_schema_ref: "schema:application",
      revision: 1, publication_digest: digest, rules: [
        { pointer: "/limit", operation: "maximum", effect: "recertify", classification: "public", nullable: false, minimum: null, maximum: null, strength_order: [] },
        { pointer: "/nested/value", operation: "locked", effect: "metadata", classification: "public", nullable: false, minimum: null, maximum: null, strength_order: [] },
      ] }],
    parent_profiles: [], source_choices: [{ ref: "source:controlled", label: "Controlled source", revision: 1, digest }],
    target_choices: [{ ref: "target:controlled", label: "Controlled target", revision: 2, digest }],
  };
}
function manifest(): Wire.ApplicationSchemaManifest {
  const input = schema("schema:input", "application", "validation"), output = schema("schema:output", "application", "serialization");
  return {
    schemas: [input, output, schema("schema:settings", "application")],
    validators: [{ validator_ref: "validator:approved", input_schema_ref: input.schema_ref, output_schema_ref: output.schema_ref }],
    owner_mappings: [{ consumer_ref: "consumer:approved" }],
  } as Wire.ApplicationSchemaManifest;
}
function contract(): Wire.ContractDraftValues {
  const exported = manifest();
  return definitionForSchemas({
    ...emptyContract(), contract_id: "controlled.operation", input_schema_ref: "schema:input", output_schema_ref: "schema:output",
    validator_refs: ["validator:approved"], consumer_refs: ["consumer:approved"],
    definition: { ...emptyContract().definition, name: "controlled.operation", semantic_operation: "controlled.operation", summary: "Controlled interface", description: "Controlled source schema boundary." },
  }, exported.schemas[0], exported.schemas[1]);
}

describe("scoped configuration authoring", () => {
  it("retains required capability closure and exact installed schema references", () => {
    const available = choices(), intent = emptyConfiguration(available);
    expect(capabilityClosure(["finops"], available.installed_owner_schemas.map(item => item.owner))).toEqual(["config", "contracts", "finops"]);
    intent.target_binding_ref = "target:controlled";
    expect(configurationIntentError(intent, available)).toBe("");
    intent.owner_schema_refs.contracts = "schema:invented";
    expect(configurationIntentError(intent, available)).toContain("exact installed");
  });
  it("rejects arbitrary targets, schema owners, unknown fields and unapproved new binding refs", () => {
    const available = choices(), original = { ...emptyConfiguration(available), target_binding_ref: "target:controlled" };
    const probes = [
      { ...original, target_binding_ref: "target:other" },
      { ...original, application_values: { finops: {} } },
      { ...original, application_values: { contracts: { unknown: "untrusted" } } },
      { ...original, contract_refs: ["contract:invented"] },
      { ...original, output_slot_refs: ["slot:invented"] },
      { ...original, secret_policy_refs: ["secret-policy:invented"] },
    ];
    for (const probe of probes) expect(configurationIntentError(probe, available)).not.toBe("");
    const retained = { ...original, contract_refs: ["contract:existing"] };
    expect(configurationIntentError(retained, available, retained)).toBe("");
  });
  it("rejects unknown envelope fields and malformed configuration values without saving raw text", () => {
    const original = emptyConfiguration(choices());
    expect(() => parseConfigurationIntent(JSON.stringify({ ...original, arbitrary_factory: "do_not_import" }))).toThrow("declared");
    expect(() => parseConfigurationIntent(JSON.stringify({ ...original, application_values: { config: "raw invalid text" } }))).toThrow("types");
    expect(() => parseConfigurationIntent('{"target_binding_ref":"first","target_binding_ref":"second"}')).toThrow("Duplicate");
  });
  it("projects actual root-local schema fields and published rules without inserting defaults", () => {
    const fields = schemaParameters({ $defs: { Mode: { type: "string", enum: ["safe", "strict"] } },
      required: ["mode"], properties: {
        mode: { $ref: "#/$defs/Mode" }, enabled: { anyOf: [{ type: "boolean" }, { type: "null" }] }, nested: { type: "object" },
      } });
    expect(fields[0].type).toBe("string"); expect(fields[0].enumValues).toEqual(["safe", "strict"]); expect(fields[0].required).toBe(true);
    expect(fields[1].type).toBe("boolean");
    expect(ownerFieldRules(choices(), "finops", "limit")[0].operation).toBe("maximum");
    expect(ownerFieldRules(choices(), "finops", "nested")[0].operation).toBe("locked");
    expect(ownerFieldRules(choices(), "config", "missing")).toEqual([]);
  });
});

describe("source-bound contract authoring", () => {
  it("assembles exact approved input/output schemas and actual validator/consumer references", () => {
    const value = contract();
    expect(contractIntentError(value, manifest())).toBe("");
    expect(value.definition.input_schema).toEqual(manifest().schemas[0].schema_definition);
    expect(parseContractIntent(JSON.stringify(value))).toEqual(value);
  });
  it("configuration schemas cannot be interface inputs and arbitrary validators/consumers are rejected", () => {
    const original = contract(), exported = manifest();
    for (const probe of [
      { ...original, input_schema_ref: "schema:settings" },
      { ...original, validator_refs: ["validator:invented"] },
      { ...original, consumer_refs: ["consumer:invented"] },
      { ...original, definition: { ...original.definition, input_schema: { type: "string" } } },
      { ...original, baseline_refs: ["contract:invented"] },
    ]) expect(contractIntentError(probe, exported)).not.toBe("");
    expect(contractIntentError(original)).toContain("approved application source");
  });
  it("requires current source schema pair and stable definition identifiers", () => {
    const original = contract();
    expect(contractIntentError({ ...original, version: "v2" }, manifest())).toContain("exact selected");
    expect(contractIntentError({ ...original, contract_id: "x", definition: { ...original.definition, contract_id: "x" } }, manifest())).toContain("3–128");
    expect(() => parseContractIntent(JSON.stringify({ ...original, source_factory: "untrusted" }))).toThrow("declared");
    expect(() => parseContractIntent(JSON.stringify({ ...original, validator_refs: [false] }))).toThrow("declared");
  });
  it("supports generic handoffs without business names or provider imports", () => {
    const original = contract(), value = definitionForSchemas({
      ...original, family: "agent_handoff", definition: { source: "component.first", target: "component.second" },
    });
    expect(value.definition.kind).toBe("agent_to_agent");
    expect(contractIntentError(value, manifest())).toBe("");
    expect(contractIntentError({ ...value, definition: { ...value.definition, target: "" } }, manifest())).toContain("source, target");
  });
  it("editor equality preserves arrays and omission while ignoring object key order", () => {
    expect(sameAuthoringIntent({ a: 1, b: [1, 2] }, { b: [1, 2], a: 1 })).toBe(true);
    expect(sameAuthoringIntent({ b: [1, 2] }, { b: [2, 1] })).toBe(false);
    expect(sameAuthoringIntent({}, { optional: null })).toBe(false);
  });
});
