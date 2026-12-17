import { api, idempotentMutation } from "./api";
import type * as Wire from "./contracts.generated";

export type Asset = Wire.CatalogueVersion;
export type Project = Wire.ProjectGeneration;
export type ProjectSummary = Wire.GenerationSummary;
export type Options = Wire.DeveloperOptions;
export type PublishInput = Wire.PublishAsset;
export type File = Wire.TemplateFile;
export type Upgrade = Wire.UpgradePreview;

export function marketplacePrefix(application: string, environment: string) {
  if (!/^application:[A-Za-z0-9_.:-]+$/.test(application) || !/^environment:[A-Za-z0-9_.:-]+$/.test(environment))
    throw new Error("Select an allocated application and its canonical environment.");
  return `/v1/marketplace/applications/${encodeURIComponent(application)}/environments/${encodeURIComponent(environment)}`;
}
export function catalogueUrl(application: string, environment: string, filters: { state?: string; kind?: string; owner?: string; cursor?: string } = {}) {
  const query = new URLSearchParams(Object.entries(filters).filter(([, value]) => value !== "").map(([key, value]) => [key, value ?? ""]));
  return marketplacePrefix(application, environment) + `/assets${query.size ? `?${query}` : ""}`;
}
export function generationUrl(application: string, environment: string, cursor = "") {
  return `${marketplacePrefix(application, environment)}/generations${cursor ? `?${new URLSearchParams({ cursor })}` : ""}`;
}
export function command<T>(path: string, revision: number, payload: unknown, subject?: string, method: "POST" | "PATCH" = "POST") {
  if (!Number.isSafeInteger(revision) || revision < 0) throw new Error("Reload the current record revision.");
  return idempotentMutation<T>(path, { schema_version: "aigp.onboarding.v1", expected_revision: revision,
    ...(subject ? { subject_ref: subject } : {}), payload }, undefined, method);
}
export const options = (application: string, environment: string) =>
  api<Options>(`${marketplacePrefix(application, environment)}/options`);
export const catalogue = (url: string) => api<Wire.CataloguePage>(url);
export const projects = (url: string) => api<Wire.OnboardingPage_GenerationSummary_>(url);
export const project = (application: string, environment: string, ref: string) =>
  api<Project>(`${marketplacePrefix(application, environment)}/generations/${encodeURIComponent(ref)}`);

export async function exactTemplate(application: string, environment: string, ref: string, expected?: { digest: string; size_bytes: number }) {
  const result = await api<{ artifact: { digest: string; size_bytes: number }; content: string }>(
    `${marketplacePrefix(application, environment)}/assets/${encodeURIComponent(ref)}/artifact`);
  const bytes = new TextEncoder().encode(result.content);
  if (expected && (expected.digest !== result.artifact.digest || expected.size_bytes !== result.artifact.size_bytes))
    throw new Error("Template descriptor differs from the selected immutable version.");
  if (!Number.isSafeInteger(result.artifact.size_bytes) || result.artifact.size_bytes < 1 || result.artifact.size_bytes > 1_048_576
    || bytes.length !== result.artifact.size_bytes || !/^sha256:[0-9a-f]{64}$/.test(result.artifact.digest))
    throw new Error("Template bytes differ from the reviewed artifact size.");
  const computed = "sha256:" + Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), value => value.toString(16).padStart(2, "0")).join("");
  if (computed !== result.artifact.digest) throw new Error("Template bytes differ from the reviewed artifact digest.");
  return result.content;
}

export function editableFiles(files: readonly File[], path: string, content: string): File[] {
  if (!files.some(file => file.path === path)) throw new Error("Select a file in the reviewed inventory.");
  return files.map(file => file.path === path ? { ...file, content } : { ...file });
}
export const protectedFiles = new Set(["requirements.txt", "aigp-project.json", "aigp-dependencies.lock.json", "contracts.json", "ci.json", "onboarding-inputs.json", "deployment-inputs.json"]);

export function checkedPublish(text: string, publisher: string): PublishInput {
  let input: PublishInput;
  try { input = JSON.parse(text) as PublishInput; } catch { throw new Error("Fix the version manifest JSON before publishing."); }
  if (!input || typeof input !== "object" || !input.manifest || !input.template || input.manifest.publisher_ref !== publisher)
    throw new Error("Publish a complete asset manifest and template under your authenticated publisher identity.");
  if (!/^[0-9]+\.[0-9]+\.[0-9]+$/.test(input.manifest.version)) throw new Error("Use an exact three-part asset version.");
  return input;
}
