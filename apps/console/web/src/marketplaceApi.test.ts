import { beforeEach, describe, expect, it, vi } from "vitest";
import { configureMutationIdentity, configureTokenProvider } from "./api";
import { catalogueUrl, checkedPublish, command, editableFiles, exactTemplate, marketplacePrefix, protectedFiles } from "./marketplaceApi";

beforeEach(() => {
  configureTokenProvider(async () => "controlled-token");
  configureMutationIdentity("controlled-publisher");
});
describe("scoped catalogue and developer payloads", () => {
  it("requires canonical coordinates and encodes owner/filter/cursor values", () => {
    expect(() => marketplacePrefix("reference", "prod")).toThrow(/allocated/);
    const url = new URL(catalogueUrl("application:enterprise:test", "environment:prod", {
      state: "approved", owner: "owner:team+ops", cursor: "opaque+/=",
    }), "https://console.invalid");
    expect(url.pathname).toBe("/v1/marketplace/applications/application%3Aenterprise%3Atest/environments/environment%3Aprod/assets");
    expect(url.searchParams.get("owner")).toBe("owner:team+ops");
    expect(url.searchParams.get("cursor")).toBe("opaque+/=");
  });
  it("keeps editable source and protected inherited metadata separate", () => {
    const files = [{ path: "application.py", content: "original" }, { path: "ci.json", content: '{"required":true}' }];
    expect(editableFiles(files, "application.py", "draft")).toEqual([{ path: "application.py", content: "draft" }, files[1]]);
    expect(files[0].content).toBe("original");
    expect(protectedFiles.has("ci.json")).toBe(true);
    expect(protectedFiles.has("requirements.txt")).toBe(true);
    expect(() => editableFiles(files, "../foreign", "")).toThrow(/reviewed inventory/);
  });
  it("preserves expected revision, exact subject, operation and authorization", async () => {
    const fetcher = vi.fn().mockResolvedValue(new Response('{"ref":"generation:1"}', { status: 200 }));
    vi.stubGlobal("fetch", fetcher);
    await command("/v1/marketplace/applications/application%3Atest/environments/environment%3Atest/generations/generation%3A1",
      2, { files: [{ path: "application.py", content: "draft" }] }, "generation:1", "PATCH");
    const options = fetcher.mock.calls[0][1];
    expect(options.method).toBe("PATCH");
    expect(options.headers.Authorization).toBe("Bearer controlled-token");
    expect(new Headers(options.headers).get("Idempotency-Key")).toBeTruthy();
    expect(JSON.parse(options.body)).toEqual({ schema_version: "aigp.onboarding.v1", expected_revision: 2,
      subject_ref: "generation:1", payload: { files: [{ path: "application.py", content: "draft" }] } });
    expect(() => command("/v1/marketplace/test", -1, {})).toThrow(/revision/);
  });
  it("does not let helper JSON publish as a different identity", () => {
    expect(() => checkedPublish("{", "principal:current")).toThrow(/Fix/);
    expect(() => checkedPublish('{"manifest":{"publisher_ref":"principal:other","version":"1.0.0"},"template":{}}', "principal:current")).toThrow(/authenticated/);
    expect(() => checkedPublish('{"manifest":{"publisher_ref":"principal:current","version":"latest"},"template":{}}', "principal:current")).toThrow(/exact/);
  });
  it("downloads exact canonical bytes and rejects stale descriptors or content tampering", async () => {
    const content = '{"files":[],"schema_version":"aigp.development.template.v1"}';
    const bytes = new TextEncoder().encode(content);
    const digest = "sha256:" + Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), value => value.toString(16).padStart(2, "0")).join("");
    const artifact = { digest, size_bytes: bytes.length };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ artifact, content }))));
    expect(await exactTemplate("application:test", "environment:test", "asset-version:1", artifact)).toBe(content);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ artifact, content: content.replace("files", "fakes") }))));
    await expect(exactTemplate("application:test", "environment:test", "asset-version:1", artifact)).rejects.toThrow(/digest/);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ artifact, content }))));
    await expect(exactTemplate("application:test", "environment:test", "asset-version:1", { ...artifact, digest: "sha256:" + "0".repeat(64) })).rejects.toThrow(/immutable version/);
  });
});
