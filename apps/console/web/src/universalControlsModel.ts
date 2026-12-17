// Universal controls as typed tabs (prototype Console › Control, owner decision 12 Dec: typed tabs plus a JSON
// view of the same value). Each tab reads only real sources: the active profile's bindings (editable, Enforce), the
// published bundle head (read only) and the owner configurations (editable, Apply). Nothing here invents a value.
import type { ControlProfile } from "./api";
import type * as Wire from "./contracts.generated";
import { configurationError } from "./controlConfigurationModel";

type ProfileField = keyof ControlProfile;
type HeadField = keyof Wire.ControlBundleHead;
// A field of the published bundle or its catalog (GET /v1/control/bundles/content).
type ContentField = `bundle.${keyof Wire.BundleContent["bundle"] & string}` | `catalog.${keyof NonNullable<Wire.BundleContent["catalog"]> & string}`;
// One Universal controls tab: the profile, head, content and configuration fields it shows, the AWS services and the owner.
export type UniversalTab = { id: string; title: string; profile: ProfileField[]; head: HeadField[]; content?: ContentField[]; configurations: string[]; aws: string; owner?: string };

// The prototype's tab order (docs/platform-planes.html, Console › Universal controls). `owner` is the value-owners.yaml row.
export const UNIVERSAL_TABS: UniversalTab[] = [
  { id: "identity", title: "Identity", profile: ["identity_profile_ref"], head: [], content: ["bundle.identity"], configurations: ["identity"], aws: "Cognito, AgentCore Identity, IAM" },
  { id: "models", title: "Models", profile: [], head: ["model_request", "catalog"], content: ["catalog.models", "catalog.model_alias_pattern", "catalog.allowed_regions"], configurations: ["inference", "routing"], aws: "Bedrock foundation models and inference profiles, IAM policies, Gateway route policies" },
  { id: "tools", title: "Tools and agents", profile: [], head: ["catalog"], content: ["catalog.tools", "bundle.catalog_arns"], configurations: ["registry"], aws: "Agent Registry, AgentCore Gateway targets, Lambda, KMS" },
  { id: "mcp", title: "MCP servers", profile: [], head: ["catalog"], content: ["catalog.mcp_servers"], configurations: ["gateway"], aws: "AgentCore Runtime, AgentCore Gateway targets, Agent Registry, AgentCore Policy" },
  { id: "memory", title: "Memory", profile: ["context_profile_ref"], head: [], content: ["bundle.memory_rules"], configurations: ["memory", "context"], aws: "AgentCore Memory, IAM, KMS" },
  { id: "kms", title: "KMS", profile: [], head: ["signing_key_arn"], content: ["bundle.keys_storage"], configurations: ["deployment"], aws: "AWS KMS key policies" },
  { id: "storage", title: "Storage", profile: [], head: ["configuration", "envelope"], configurations: ["durable", "cache"], aws: "KMS, S3 (Object Lock, lifecycle), DynamoDB PITR, AWS Backup" },
  { id: "sinks", title: "Sinks", profile: ["observability_profile_ref", "health_profile_ref"], head: [], content: ["bundle.sinks"], configurations: ["observability", "health"], aws: "CloudWatch, AgentCore Observability, X-Ray, CloudTrail, S3" },
  { id: "policies", title: "Policies", profile: ["policy_profile_refs", "mode"], head: ["policies"], content: ["bundle.mode", "bundle.denied_iam_actions"], configurations: ["policies"], aws: "AgentCore Policy (Cedar and Dogwood), Bedrock Guardrails" },
  { id: "guardrails", title: "Guardrails", profile: ["guardrail_profile_refs"], head: ["guardrails"], content: ["bundle.guardrails", "catalog.guardrail"], configurations: ["guardrails"], aws: "Amazon Bedrock Guardrails", owner: "guardrail-definition" },
  { id: "interceptors", title: "Interceptors", profile: [], head: [], content: ["bundle.interceptors"], configurations: ["gateway"], aws: "Lambda (synchronous invoke), AgentCore Gateway interceptors" },
  { id: "budgets", title: "Budgets and resilience", profile: ["finops_profile_ref", "rate_limit_profile_refs"], head: ["budgets", "gateway_budget"], content: ["bundle.resilience"], configurations: ["finops"], aws: "AWS Budgets actions, Service Quotas, AppConfig, Gateway admission, AgentCore Policy", owner: "budget-caps" },
  { id: "quality", title: "Quality bars", profile: ["evaluation_profile_refs", "hitl_profile_ref"], head: [], content: ["bundle.evaluation_refs", "catalog.fallback_drills"], configurations: ["evaluation", "hitl"], aws: "AgentCore Evaluations" },
  { id: "security", title: "Security standards", profile: ["deployment_profile_ref"], head: [], content: ["bundle.security_standard_refs"], configurations: ["iam"], aws: "AWS Security Agent, IAM Access Analyzer" },
  { id: "cicd", title: "CI/CD baseline", profile: ["ci_profile_ref", "cd_profile_ref"], head: [], content: ["catalog.ci_cd", "bundle.stages"], configurations: ["ci", "cd"], aws: "CodePipeline and CodeBuild (CI), AWS Step Functions (CD), AWS AppConfig", owner: "stage-lists" },
  { id: "practices", title: "AIGP best practices", profile: ["contract_profile_refs"], head: [], content: ["bundle.best_practice_refs"], configurations: ["contracts", "testing"], aws: "Build Review agent, CodeBuild" },
];

// The editable value of a tab: its profile bindings and its owner configurations. The JSON editor edits exactly this.
export type TabValue = { profile: Record<string, unknown>; configuration: Record<string, Record<string, unknown> | null> };
// The configuration entry for a capability, and a tab's editable value from the active profile and those entries.
export const entryFor = (entries: Wire.ControlConfigurationEntry[], capability: string) => entries.find(item => item.capability === capability);
export function tabValue(tab: UniversalTab, active: ControlProfile | undefined, entries: Wire.ControlConfigurationEntry[]): TabValue {
  return {
    profile: Object.fromEntries(tab.profile.map(field => [field, active?.[field] ?? null])),
    configuration: Object.fromEntries(tab.configurations.filter(capability => entryFor(entries, capability)).map(capability => [capability, entryFor(entries, capability)!.configuration ?? null])),
  };
}
// The tab's fields of the bundle head; null with no head or no head fields.
export const headValue = (tab: UniversalTab, head: Wire.ControlBundleHead | null | undefined) =>
  head && tab.head.length ? Object.fromEntries(tab.head.map(field => [field, head[field] ?? null])) : null;

// The tab's fields of the published bundle and catalog, keyed by their path; null with no content or no fields.
export function contentValue(tab: UniversalTab, content: Wire.BundleContent | null | undefined) {
  if (!content || !tab.content?.length) return null;
  return Object.fromEntries(tab.content.map(path => {
    const [part, field] = path.split(".") as ["bundle" | "catalog", string];
    const source = content[part] as Record<string, unknown> | null;
    return [path, source ? source[field] ?? null : null];
  }));
}

// Validate an edited tab value and say what changed. Profile fields keep their type; configurations follow the SDK schema.
export function tabEdit(text: string, tab: UniversalTab, current: TabValue, entries: Wire.ControlConfigurationEntry[]):
  { value?: TabValue; profileChanged: boolean; configurations: string[]; error: string } {
  const none = { profileChanged: false, configurations: [] as string[] };
  let parsed: unknown;
  try { parsed = JSON.parse(text); } catch { return { ...none, error: "Invalid JSON. Check quotation marks, commas, and brackets." }; }
  if (!isObject(parsed) || Object.keys(parsed).some(key => key !== "profile" && key !== "configuration") || !isObject(parsed.profile) || !isObject(parsed.configuration))
    return { ...none, error: "Use an object with exactly profile and configuration." };
  const profile = parsed.profile, configuration = parsed.configuration as Record<string, unknown>;
  if (!sameKeys(profile, current.profile)) return { ...none, error: `profile accepts exactly ${tab.profile.join(", ") || "no fields"} in this tab.` };
  if (!sameKeys(configuration, current.configuration)) return { ...none, error: `configuration accepts exactly ${Object.keys(current.configuration).join(", ") || "no capabilities"} in this tab.` };
  for (const [field, value] of Object.entries(profile)) {
    if (field === "mode") { if (!["enforce", "canary", "log_only"].includes(value as string)) return { ...none, error: "Choose enforce, canary, or log_only for the control mode." }; continue; }
    if (Array.isArray(current.profile[field])) {
      if (!Array.isArray(value) || value.some(item => typeof item !== "string" || !item.trim()) || new Set(value).size !== value.length) return { ...none, error: `${field} is a list of unique, nonempty profile references.` };
    } else if (value !== null && (typeof value !== "string" || !value.trim())) return { ...none, error: `${field} is a nonempty profile reference, or null to clear it.` };
  }
  const changed: string[] = [];
  for (const [capability, value] of Object.entries(configuration)) {
    if (same(value, current.configuration[capability])) continue;
    const error = configurationError(JSON.stringify(value), entryFor(entries, capability)!);
    if (error) return { ...none, error: `configuration.${capability}: ${error}` };
    changed.push(capability);
  }
  return { value: parsed as TabValue, profileChanged: !same(profile, current.profile), configurations: changed, error: "" };
}

// ARN badges: the format is checked here; Region and existence come from POST /v1/control/arn-checks, which answers
// not-checked for any type the Console has no read grant for (never shown as validated).
export const MAX_ARN_CHECKS = 20;
const ARN = /^arn:aws(-cn|-us-gov)?:[a-z0-9-]+:[a-z0-9-]*:(\d{12})?:[^\s]+$/;
// Whether a value is an ARN to badge, and whether its format is valid.
export const looksLikeArn = (value: unknown): value is string => typeof value === "string" && value.startsWith("arn:");
export const arnFormatValid = (value: string) => ARN.test(value);

// Flatten a value into labelled rows for a key/value table; arrays of flat objects become their own table.
export type Row = { path: string; value: unknown };
export function rows(value: unknown, prefix = ""): Row[] {
  if (isObject(value)) {
    const entries = Object.entries(value);
    return entries.length ? entries.flatMap(([key, child]) => rows(child, prefix ? `${prefix}.${key}` : key)) : [{ path: prefix, value: {} }];
  }
  if (Array.isArray(value) && value.some(item => isObject(item) || Array.isArray(item))) return value.flatMap((item, index) => rows(item, `${prefix}[${index}]`));
  return [{ path: prefix, value }];
}
// Display text for a value: "Not set", a joined list or "None", "{}" for an object, else the value.
export const valueText = (value: unknown) => value === null || value === undefined ? "Not set" : Array.isArray(value) ? (value.length ? value.join(", ") : "None") : isObject(value) ? "{}" : String(value);

const isObject = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const sameKeys = (left: Record<string, unknown>, right: Record<string, unknown>) => {
  const a = Object.keys(left).sort(), b = Object.keys(right).sort();
  return a.length === b.length && a.every((key, index) => key === b[index]);
};
const same = (left: unknown, right: unknown) => JSON.stringify(left) === JSON.stringify(right);

// Policy Drafting Apply: map the agent's proposed_configuration onto this tab's editable value. A key that is a
// profile field or an owner capability of the tab replaces that part; anything else is listed and not applied.
export function applyProposal(tab: UniversalTab, current: TabValue, proposed: Record<string, unknown>): { value: TabValue; unmapped: string[] } {
  const source = isObject(proposed.profile) || isObject(proposed.configuration)
    ? { ...(isObject(proposed.profile) ? proposed.profile : {}), ...(isObject(proposed.configuration) ? proposed.configuration : {}) } : proposed;
  const value: TabValue = { profile: { ...current.profile }, configuration: { ...current.configuration } }, unmapped: string[] = [];
  for (const [key, item] of Object.entries(source)) {
    if (key in current.profile) value.profile[key] = item;
    else if (key in current.configuration && (isObject(item) || item === null)) value.configuration[key] = item;
    else unmapped.push(key);
  }
  return { value, unmapped };
}
