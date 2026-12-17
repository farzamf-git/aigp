import type * as Wire from "./contracts.generated";

export type ConfigurationField = Wire.ControlConfigurationField;
export type ConfigurationEntry = Wire.ControlConfigurationEntry;
export type IdentityConfiguration = Wire.IdentityConfiguration;
export type ControlConfigurationView = Wire.ControlConfigurationProjection;

export function configurationFieldGroups(fields: ConfigurationField[]): { label: string; fields: ConfigurationField[] }[] {
  const groups = new Map<string, ConfigurationField[]>();
  for (const field of fields) {
    const label = field.required || /^(enabled|name|provider|discovery_url|gateway_url|gateway_arn|plan_id|plan_version|application|environment|use_case)$/.test(field.name)
      ? "Core setup"
      : /(credential|identity|principal|audience|client|oauth|claim|scope|tenant|cognito|authentication|consent|policy_engine)/.test(field.name) ? "Identity, authorization and scope"
      : /(budget|limit|minute|attempt|timeout|threshold|window|retry|ratio|quota|cost|currency|rate_card)/.test(field.name) ? "Limits, resilience and cost"
      : /(contract|schema|source|target|route|routing|model|semantic|complexity|prompt|guardrail)/.test(field.name) ? "Routes and contracts"
      : /(trace|metric|log|telemetry|heartbeat|probe|signal|synthetics|health|oam|namespace)/.test(field.name) ? "Visibility and health"
      : "Storage and integration";
    groups.set(label, [...(groups.get(label) ?? []), field]);
  }
  return ["Core setup", "Identity, authorization and scope", "Routes and contracts", "Limits, resilience and cost", "Visibility and health", "Storage and integration"]
    .filter(label => groups.has(label)).map(label => ({ label, fields: groups.get(label)! }));
}

export function configurationDraft(entry: ConfigurationEntry): Record<string, unknown> {
  if (entry.configuration) return structuredClone(entry.configuration);
  return Object.fromEntries(entry.fields.filter(field => field.default_value !== null).map(field => [field.name, structuredClone(field.default_value)]));
}
export function configurationValueText(value: unknown): string {
  return value === undefined ? "Not configured" : value === null ? "No value configured" : typeof value === "object" ? JSON.stringify(value, null, 2) : String(value);
}
function schemaAllowsType(value: unknown, definition: unknown, root: Record<string, unknown>): boolean {
  if (!definition || typeof definition !== "object" || Array.isArray(definition)) return false;
  const schema = definition as Record<string, unknown>;
  if (typeof schema.$ref === "string") {
    const defs = root.$defs as Record<string, unknown> | undefined;
    return schemaAllowsType(value, defs?.[schema.$ref.split("/").at(-1)!], root);
  }
  if (Array.isArray(schema.anyOf)) return schema.anyOf.some(item => schemaAllowsType(value, item, root));
  if (Array.isArray(schema.enum)) return schema.enum.includes(value);
  return schema.type === "null" ? value === null : schema.type === "array" ? Array.isArray(value)
    : schema.type === "object" ? value !== null && typeof value === "object" && !Array.isArray(value)
    : schema.type === "integer" ? Number.isInteger(value)
    : schema.type === "number" ? typeof value === "number" && Number.isFinite(value)
    : schema.type === "string" ? typeof value === "string" : schema.type === "boolean" ? typeof value === "boolean" : false;
}
export function configurationError(text: string, entry: ConfigurationEntry): string {
  let parsed: unknown;
  try { parsed = JSON.parse(text); } catch { return "Use valid JSON; check quotation marks, commas and brackets."; }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return "Use a configuration object.";
  const value = parsed as Record<string, unknown>, fields = new Map(entry.fields.map(field => [field.name, field]));
  for (const key of Object.keys(value)) if (!fields.has(key)) return `${key} is outside the ${entry.schema_name} schema.`;
  for (const field of entry.fields) {
    const current = value[field.name];
    if (current === undefined) { if (field.required) return `${field.label} is required by ${entry.schema_name}.`; continue; }
    if (current === null && !field.required) continue;
    if (field.enum_values.length) {
      if (!field.enum_values.includes(String(current))) return `Choose a supported ${field.label.toLowerCase()}.`;
      continue;
    }
    const root = entry.configuration_schema ?? {}, properties = root.properties as Record<string, unknown> | undefined;
    // Decimal and other SDK unions can canonically serialize to either number
    // or string; honor the actual schema rather than its first projected type.
    if (schemaAllowsType(current, properties?.[field.name], root)) continue;
    const type = field.type;
    if ((type === "string" && typeof current !== "string") || (type === "boolean" && typeof current !== "boolean")
      || (type === "integer" && !Number.isInteger(current)) || (type === "number" && (typeof current !== "number" || !Number.isFinite(current)))
      || (type === "array" && !Array.isArray(current)) || (type === "object" && (!current || typeof current !== "object" || Array.isArray(current)))) return `${field.label} must be ${type === "integer" ? "an integer" : `a ${type}`}.`;
    if (field.required && typeof current === "string" && !current.trim()) return `${field.label} is required.`;
  }
  return "";
}
