import { describe, expect, it } from "vitest";
import { configurationDraft, configurationError, configurationFieldGroups, configurationValueText, type ConfigurationEntry } from "./controlConfigurationModel";
const entry = {
  schema_name: "GatewayConfig", configuration: null,
  fields: [
    { name: "endpoint", label: "Endpoint", required: true, type: "string", description: "", enum_values: [], default_value: null },
    { name: "timeout", label: "Timeout", required: false, type: "integer", description: "", enum_values: [], default_value: 30 },
    { name: "mode", label: "Mode", required: false, type: "string", description: "", enum_values: ["enforce", "canary"], default_value: "enforce" },
    { name: "targets", label: "Targets", required: false, type: "array", description: "", enum_values: [], default_value: [] },
  ],
} as unknown as ConfigurationEntry;
describe("canonical blueprint configuration drafts", () => {
  it("uses SDK defaults without inventing required values or mutating saved configuration", () => {
    expect(configurationDraft(entry)).toEqual({ timeout: 30, mode: "enforce", targets: [] });
    const configured = { ...entry, configuration: { endpoint: "https://example.invalid", targets: ["tool:lookup"] } };
    const draft = configurationDraft(configured); (draft.targets as string[]).push("tool:other");
    expect(configured.configuration.targets).toEqual(["tool:lookup"]);
  });
  it("rejects unsupported fields, missing required values and type/enum errors before a CAS request", () => {
    for (const input of [
      "null", "[]", "{", '{"endpoint":""}', '{"endpoint":"x","control_profile_ref":"bypass"}',
      '{"endpoint":"x","timeout":1.5}', '{"endpoint":"x","mode":"disabled"}', '{"endpoint":"x","targets":"tool:a"}',
    ]) expect(configurationError(input, entry)).toBeTruthy();
    expect(configurationError('{"endpoint":"x","timeout":40,"targets":["tool:a"]}', entry)).toBe("");
  });
  it("distinguishes missing configuration, explicit null and actual recorded values", () => {
    expect(configurationValueText(undefined)).toBe("Not configured");
    expect(configurationValueText(null)).toBe("No value configured");
    expect(configurationValueText(false)).toBe("false");
    expect(configurationValueText({ mode: "enforce" })).toContain('"mode": "enforce"');
  });
  it("keeps canonical SDK decimal unions and enum references editable without rejecting their serialized type", () => {
    const decimal = {
      ...entry, fields: [{ ...entry.fields[1], name: "budget", type: "number" }],
      configuration_schema: { properties: { budget: { anyOf: [{ type: "number" }, { type: "string" }] } } },
    };
    expect(configurationError('{"budget":"5.00"}', decimal)).toBe("");
    expect(configurationError('{"budget":false}', decimal)).toBeTruthy();
    const enumRef = { ...entry, fields: [{ ...entry.fields[2], type: "object" }] };
    expect(configurationError('{"mode":"enforce"}', enumRef)).toBe("");
  });
  it("groups every canonical SDK input exactly once while keeping required setup visible", () => {
    const groups = configurationFieldGroups(entry.fields);
    expect(groups.flatMap(item => item.fields)).toHaveLength(entry.fields.length);
    expect(new Set(groups.flatMap(item => item.fields.map(field => field.name))).size).toBe(entry.fields.length);
    expect(groups[0].label).toBe("Core setup");
    expect(groups[0].fields[0].name).toBe("endpoint");
  });
});
