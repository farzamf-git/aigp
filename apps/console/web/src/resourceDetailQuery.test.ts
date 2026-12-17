import { QueryClient } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import type { ResourceDetail, ResourceInstance } from "./api";
import { resourceDetailQuery } from "./resourceDetailQuery";

const application = "application:one", authority = "scope:one-prod", environment = "environment:prod";
const identity = JSON.stringify(["actor:one", ["fleet:read"], [authority], { "fleet:read": [authority] }]);
function instance(changes: Partial<ResourceInstance> = {}): ResourceInstance {
  return {
    resource_ref: "entry:gateway", application_ref: application, environment,
    capability: "gateway", configuration: {}, configuration_digest: null, cost: null,
    delivery_setup_snapshot: null, deployment_ref: null, expires_at: null,
    group_id: "shared", instance_kind: "registered-resource", inventory: null,
    label: "Gateway", lineage_refs: [], location_ref: null, model_refs: [], observed_at: null,
    owner_ref: null, ownership: null, provider: null, runtime_refs: [],
    status: "registered", status_source: "registry:approved", system_ref: null, use_case: null, version: null,
    ...changes,
  };
}
function detail(changes: Partial<ResourceInstance> = {}): ResourceDetail {
  return {
    instance: instance(changes), control_events: [], events: [], evidence: [], logs: [], spans: [],
    log_status: "unavailable", trace_status: "unavailable", telemetry_observed_at: null,
    telemetry_reason: "No measured observation", telemetry_resource_ref: null, telemetry_source: null,
  };
}
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

describe("shared owner and principal resource detail", () => {
  it("reuses the exact validated bookmark cache entry for foreground inspection", async () => {
    const response = detail(), request = vi.spyOn(api, "operationResource").mockResolvedValue(response);
    const client = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } });
    try {
      await client.prefetchQuery(resourceDetailQuery(instance(), authority, environment, true, identity));
      const foreground = await client.fetchQuery(resourceDetailQuery(instance(), authority, environment, true, identity));
      expect(foreground).toBe(response);
      expect(request).toHaveBeenCalledTimes(1);
      expect(request.mock.calls[0].slice(0, 3)).toEqual(["entry:gateway", authority, environment]);
    } finally { client.clear(); }
  });

  it("coalesces an in-flight bookmark and foreground read instead of enqueueing a second request", async () => {
    let resolve!: (value: ResourceDetail) => void;
    const held = new Promise<ResourceDetail>(done => { resolve = done; });
    const request = vi.spyOn(api, "operationResource").mockReturnValue(held);
    const client = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } });
    try {
      const background = client.prefetchQuery(resourceDetailQuery(instance(), authority, environment, true, identity));
      const foreground = client.fetchQuery(resourceDetailQuery(instance(), authority, environment, true, identity));
      expect(request).toHaveBeenCalledTimes(1);
      const response = detail(); resolve(response);
      await background;
      expect(await foreground).toBe(response);
      expect(request).toHaveBeenCalledTimes(1);
    } finally { client.clear(); }
  });

  it("separates a changed actor or grant set, authority, environment, resource and legacy mode", () => {
    const key = resourceDetailQuery(instance(), authority, environment, true, identity).queryKey;
    const variants = [
      resourceDetailQuery(instance(), authority, environment, true, JSON.stringify(["actor:two"])),
      resourceDetailQuery(instance(), authority, environment, true, JSON.stringify(["actor:one", ["execute:read"]])),
      resourceDetailQuery(instance(), "scope:two-prod", environment, true, identity),
      resourceDetailQuery(instance(), authority, "environment:dev", true, identity),
      resourceDetailQuery(instance({ resource_ref: "entry:other" }), authority, environment, true, identity),
      resourceDetailQuery(instance(), authority, environment, false, identity),
    ];
    for (const query of variants) expect(query.queryKey).not.toEqual(key);
  });

  it("does not reuse an earlier principal's valid cached evidence after authority changes", async () => {
    const request = vi.spyOn(api, "operationResource").mockResolvedValue(detail());
    const client = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } });
    try {
      await client.prefetchQuery(resourceDetailQuery(instance(), authority, environment, true, identity));
      await client.fetchQuery(resourceDetailQuery(instance(), authority, environment, true, "actor:two-new-grants"));
      expect(request).toHaveBeenCalledTimes(2);
    } finally { client.clear(); }
  });

  it.each([
    { resource_ref: "entry:foreign" },
    { application_ref: "application:foreign" },
    { environment: "environment:foreign" },
  ])("rejects mismatched response coordinates without filling the shared cache: %j", async changes => {
    vi.spyOn(api, "operationResource").mockResolvedValue(detail(changes));
    const client = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } });
    const query = resourceDetailQuery(instance(), authority, environment, true, identity);
    try {
      await expect(client.fetchQuery(query)).rejects.toThrow(/authorized workspace/);
      expect(client.getQueryData(query.queryKey)).toBeUndefined();
      expect(client.getQueryState(query.queryKey)?.status).toBe("error");
    } finally { client.clear(); }
  });

  it.each([application, authority])("retains its allowed canonical/composite application projection: %s", async selected => {
    const response = detail({ application_ref: selected }), request = vi.spyOn(api, "operationResource").mockResolvedValue(response);
    const controller = new AbortController();
    const query = resourceDetailQuery(instance(), authority, environment, true, identity);
    await expect(query.queryFn({ signal: controller.signal })).resolves.toBe(response);
    expect(request.mock.calls[0][3]).toBe(controller.signal);
    expect(query.retry).toBe(false);
  });

  it.each(["query", "parent"] as const)("propagates %s cancellation to the combined API signal", async cancelled => {
    const request = vi.spyOn(api, "operationResource").mockResolvedValue(detail());
    const queryController = new AbortController(), parentController = new AbortController();
    const query = resourceDetailQuery(instance(), authority, environment, true, identity, parentController.signal);
    await query.queryFn({ signal: queryController.signal });
    const forwarded = request.mock.calls[0][3]!;
    expect(forwarded.aborted).toBe(false);
    (cancelled === "query" ? queryController : parentController).abort();
    expect(forwarded.aborted).toBe(true);
  });

  it("keeps the legacy endpoint unqualified and encodes references as one path component", async () => {
    const fetcher = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify(detail()), {
      status: 200, headers: { "Content-Type": "application/json" },
    }));
    vi.stubGlobal("fetch", fetcher);
    api.configureTokenProvider(async () => null);
    const controller = new AbortController();
    await api.operationResource("resource:legacy", undefined, undefined, controller.signal);
    await api.operationResource("entry:one/../../control?application_ref=foreign", authority, environment, controller.signal);
    expect(fetcher.mock.calls[0][0]).toBe("/v1/operations/resources/resource%3Alegacy");
    expect(fetcher.mock.calls[1][0]).toBe(
      "/v1/operations/resources/entry%3Aone%2F..%2F..%2Fcontrol%3Fapplication_ref%3Dforeign"
      + "?application_ref=scope%3Aone-prod&environment=environment%3Aprod",
    );
    expect(() => api.operationResource("entry:one", authority)).toThrow(/both/);
  });
});
