import type * as Wire from "./contracts.generated";
import { platformCatalog } from "./platformCatalog";
import { parseReviewedObject } from "./reviewedJson";

export type SchemaParameter = {
  name: string; label: string; description: string; required: boolean;
  type: string; enumValues: unknown[]; definition: Record<string, unknown>;
};

const object = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);
const strings = (value: unknown): value is string[] =>
  Array.isArray(value) && value.every(item => typeof item === "string");

/** This is editor equality only; authoritative digests are always server supplied. */
export function sameAuthoringIntent(left: unknown, right: unknown): boolean {
  const normalized = (value: unknown): unknown => Array.isArray(value) ? value.map(normalized)
    : object(value) ? Object.fromEntries(Object.keys(value).sort().map(key => [key, normalized(value[key])])) : value;
  return JSON.stringify(normalized(left)) === JSON.stringify(normalized(right));
}

export function capabilityClosure(selected: string[], available: string[]): string[] {
  const allowed = new Set(available), closure = new Set(selected.filter(item => allowed.has(item)));
  for (const entry of platformCatalog) if (entry.required && allowed.has(entry.name)) closure.add(entry.name);
  let changed = true;
  while (changed) {
    changed = false;
    for (const entry of platformCatalog) if (closure.has(entry.name)) {
      for (const dependency of [...entry.package_requires, ...entry.profile_requires]) {
        if (allowed.has(dependency) && !closure.has(dependency)) { closure.add(dependency); changed = true; }
      }
    }
  }
  return [...closure].sort();
}

export function emptyConfiguration(choices: Wire.ConfigurationAuthoringChoices): Wire.ConfigurationDraftValues {
  const selected = capabilityClosure([], choices.installed_owner_schemas.map(item => item.owner));
  return {
    selected_capabilities: selected,
    owner_schema_refs: Object.fromEntries(selected.map(owner => [owner, choices.installed_owner_schemas.find(item => item.owner === owner)!.schema_ref])),
    application_values: {}, target_binding_ref: "", contract_refs: [], output_slot_refs: [], secret_policy_refs: [],
  };
}

export function parseConfigurationIntent(text: string): Wire.ConfigurationDraftValues {
  const value = parseReviewedObject(text);
  const keys = ["selected_capabilities", "owner_schema_refs", "application_values", "target_binding_ref", "contract_refs", "output_slot_refs", "secret_policy_refs"];
  if (Object.keys(value).some(key => !keys.includes(key)) || keys.some(key => !(key in value)))
    throw new Error("Keep the declared configuration draft fields; owner values belong under application_values.");
  if (!strings(value.selected_capabilities) || !object(value.owner_schema_refs)
    || !Object.values(value.owner_schema_refs).every(item => typeof item === "string")
    || !object(value.application_values) || !Object.values(value.application_values).every(object)
    || typeof value.target_binding_ref !== "string" || !strings(value.contract_refs)
    || !strings(value.output_slot_refs) || !strings(value.secret_policy_refs))
    throw new Error("Configuration fields must retain their declared object, list and reference types.");
  return value as Wire.ConfigurationDraftValues;
}

export function configurationIntentError(value: Wire.ConfigurationDraftValues, choices: Wire.ConfigurationAuthoringChoices,
  retained?: Wire.ConfigurationDraftValues): string {
  const owners = new Map(choices.installed_owner_schemas.map(item => [item.owner, item]));
  const selected = new Set(value.selected_capabilities);
  if (!selected.size || selected.size !== value.selected_capabilities.length || selected.size > 29)
    return "Select a unique set of installed AIGP capabilities.";
  if (value.selected_capabilities.some(item => !owners.has(item))) return "Only installed AIGP capabilities can be selected.";
  if (!sameAuthoringIntent(capabilityClosure(value.selected_capabilities, [...owners.keys()]), [...selected].sort()))
    return "Retain the required AIGP capabilities and their dependency closure.";
  if (Object.keys(value.owner_schema_refs).length !== selected.size
    || value.selected_capabilities.some(owner => value.owner_schema_refs[owner] !== owners.get(owner)!.schema_ref))
    return "Bind every selected owner to its exact installed SDK schema.";
  if (Object.keys(value.application_values).some(owner => !selected.has(owner)))
    return "An application override belongs to an unselected owner.";
  for (const [owner, values] of Object.entries(value.application_values)) {
    const properties = owners.get(owner)!.schema_definition.properties;
    if (!object(properties) || Object.keys(values).some(name => !(name in properties)))
      return `Use the declared ${owner} SDK parameters only.`;
  }
  if (!choices.target_choices.some(item => item.ref === value.target_binding_ref))
    return "Select a currently approved target binding.";
  for (const field of ["contract_refs", "output_slot_refs", "secret_policy_refs"] as const) {
    if (value[field].some(ref => !retained?.[field].includes(ref)))
      return "New contract, output-slot and secret-policy bindings need an approved authoring catalogue. Existing saved bindings can be retained.";
  }
  return "";
}

export function schemaParameters(schema: Record<string, unknown>): SchemaParameter[] {
  const properties = object(schema.properties) ? schema.properties : {};
  const required = strings(schema.required) ? new Set(schema.required) : new Set<string>();
  const resolve = (value: unknown): Record<string, unknown> => {
    if (!object(value)) return {};
    if (typeof value.$ref === "string" && value.$ref.startsWith("#/$defs/") && object(schema.$defs)) {
      const key = value.$ref.slice("#/$defs/".length).replaceAll("~1", "/").replaceAll("~0", "~");
      return object(schema.$defs[key]) ? { ...schema.$defs[key], ...value } : value;
    }
    return value;
  };
  return Object.entries(properties).map(([name, raw]) => {
    let definition = resolve(raw);
    if (Array.isArray(definition.anyOf)) {
      const choices = definition.anyOf.map(resolve).filter(item => item.type !== "null");
      if (choices.length === 1) definition = { ...definition, ...choices[0] };
    }
    return {
      name, label: typeof definition.title === "string" ? definition.title : name.replaceAll("_", " "),
      description: typeof definition.description === "string" ? definition.description : "Installed SDK parameter.",
      required: required.has(name), type: typeof definition.type === "string" ? definition.type : "value",
      enumValues: Array.isArray(definition.enum) ? definition.enum : [], definition,
    };
  });
}

export function ownerFieldRules(choices: Wire.ConfigurationAuthoringChoices, owner: string, name: string): Wire.FieldRule[] {
  const pointer = "/" + name.replaceAll("~", "~0").replaceAll("/", "~1");
  const schemaRef = choices.installed_owner_schemas.find(item => item.owner === owner)?.schema_ref;
  return choices.rule_sets.filter(item => item.capability === owner && item.owner_schema_ref === schemaRef).flatMap(item => item.rules)
    .filter(item => item.pointer === pointer || item.pointer.startsWith(pointer + "/"));
}

export function definitionForSchemas(values: Wire.ContractDraftValues, input?: Wire.SchemaDescriptor, output?: Wire.SchemaDescriptor): Wire.ContractDraftValues {
  const definition = values.family === "interface" ? {
    ...values.definition, contract_id: values.contract_id, version: values.version,
    ...(input ? { input_schema: input.schema_definition } : {}),
    ...(output ? { output_schema: output.schema_definition } : {}),
  } : {
    ...values.definition, name: values.contract_id, version: values.version, kind: "agent_to_agent",
    input_schema_ref: values.input_schema_ref, output_schema_ref: values.output_schema_ref,
  };
  return { ...values, definition };
}

export function emptyContract(family: Wire.ContractDraftValues["family"] = "interface"): Wire.ContractDraftValues {
  return {
    family, contract_id: "", version: "v1", input_schema_ref: "", output_schema_ref: "", validator_refs: [],
    consumer_refs: [], sensitivity_classifications: {}, synthetic_examples: [], baseline_refs: [],
    definition: family === "interface"
      ? { contract_id: "", version: "v1", semantic_operation: "", name: "", summary: "", description: "", kinds: ["api"],
        input_schema: {}, output_schema: {}, errors: [], idempotency: "none", pagination: "none", sensitive_fields: [],
        read_only: false, destructive: false, open_world: false, deprecated: false, replacement_ref: null }
      : { name: "", version: "v1", kind: "agent_to_agent", source: "", target: "", input_schema_ref: "", output_schema_ref: "", description: "", attributes: {} },
  };
}

export function parseContractIntent(text: string): Wire.ContractDraftValues {
  const value = parseReviewedObject(text);
  const keys = ["family", "contract_id", "version", "definition", "input_schema_ref", "output_schema_ref", "validator_refs",
    "consumer_refs", "sensitivity_classifications", "synthetic_examples", "baseline_refs"];
  if (Object.keys(value).some(key => !keys.includes(key)) || keys.some(key => !(key in value))
    || !["interface", "agent_handoff", "phase_boundary"].includes(String(value.family))
    || typeof value.contract_id !== "string" || typeof value.version !== "string" || !object(value.definition)
    || typeof value.input_schema_ref !== "string" || typeof value.output_schema_ref !== "string"
    || !strings(value.validator_refs) || !strings(value.consumer_refs) || !strings(value.baseline_refs)
    || !object(value.sensitivity_classifications) || !Object.values(value.sensitivity_classifications).every(item => typeof item === "string")
    || !Array.isArray(value.synthetic_examples) || !value.synthetic_examples.every(object))
    throw new Error("Keep the declared contract fields and their schema/reference types.");
  return value as Wire.ContractDraftValues;
}

export function contractIntentError(value: Wire.ContractDraftValues, manifest?: Wire.ApplicationSchemaManifest,
  retained?: Wire.ContractDraftValues): string {
  if (!manifest) return "Select an approved application source inventory before saving this contract.";
  if (!value.contract_id.trim() || !value.version.trim()) return "Enter a contract identifier and version.";
  const input = manifest.schemas.find(item => item.schema_ref === value.input_schema_ref && item.schema_mode === "validation");
  const output = manifest.schemas.find(item => item.schema_ref === value.output_schema_ref && item.schema_mode === "serialization");
  if (!input || !output) return "Choose approved validation input and serialization output schemas.";
  const validators = manifest.validators.filter(item => item.input_schema_ref === input.schema_ref && item.output_schema_ref === output.schema_ref);
  if (!value.validator_refs.length || value.validator_refs.some(ref => !validators.some(item => item.validator_ref === ref)))
    return "Select an approved validator for this exact schema pair.";
  if (value.consumer_refs.some(ref => !manifest.owner_mappings.some(item => item.consumer_ref === ref)))
    return "Select approved source-bound consumer references.";
  if (value.baseline_refs.some(ref => !retained?.baseline_refs.includes(ref)))
    return "New compatibility baselines require approved catalogue choices; retain the saved baselines until those choices are available.";
  if (value.family === "interface") {
    if (value.definition.contract_id !== value.contract_id || value.definition.version !== value.version
      || !sameAuthoringIntent(value.definition.input_schema, input.schema_definition)
      || !sameAuthoringIntent(value.definition.output_schema, output.schema_definition))
      return "The interface definition must use the exact selected source schemas, identifier and version.";
    if (!/^[A-Za-z][A-Za-z0-9_.-]{2,127}$/.test(value.contract_id) || !/^v[1-9][0-9]*$/.test(value.version))
      return "Interface identifiers need 3–128 supported characters; versions use v1, v2, and so on.";
    if (!["name", "semantic_operation", "summary", "description"].every(key => typeof value.definition[key] === "string" && String(value.definition[key]).trim()))
      return "Complete the interface name, semantic operation, summary and description.";
  } else if (value.definition.name !== value.contract_id || value.definition.version !== value.version
    || value.definition.kind !== "agent_to_agent" || value.definition.input_schema_ref !== input.schema_ref
    || value.definition.output_schema_ref !== output.schema_ref || !value.definition.source || !value.definition.target)
    return "Bind the handoff definition to its source, target and exact selected schema references.";
  return "";
}
