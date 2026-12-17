import { afterEach, describe, expect, it, vi } from "vitest";
import { MutationObserver, QueryClient } from "@tanstack/react-query";
import { captureSessionOrigin, completeCallbackOnce, endSessionQueries, refreshSessionQueries, safeReturnPath, signInReturnPath, startSignInOnce, validateRuntimeConfig } from "./session";

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe("OIDC return paths", () => {
  it.each(["/authenticate", "/authenticate/", "/%61uthenticate%2f?code=secret&state=old",
    "/execute?code=secret", "/execute?state=old", "/execute#error_description=secret",
    "/execute#access_token=secret", "/execute?id_token=secret"])("does not reuse credential callback destination %s", value => {
    expect(safeReturnPath(value, "https://console.example")).toBe("/");
    expect(signInReturnPath(new URL(value, "https://console.example"))).toBe("/");
  });
  it("consumes a pending callback once and never reuses a failed authorization code", async () => {
    const attempt = {};
    const complete = vi.fn().mockRejectedValue(new Error("Code consumed"));
    const first = completeCallbackOnce(attempt, complete);
    const duplicate = completeCallbackOnce(attempt, complete);
    expect(duplicate).toBe(first);
    await expect(first).rejects.toThrow("Code consumed");
    await expect(completeCallbackOnce(attempt, complete)).rejects.toThrow("Code consumed");
    expect(complete).toHaveBeenCalledTimes(1);
  });
  it("starts one redirect while pending and permits a fresh redirect only after a start failure", async () => {
    let release!: () => void;
    const start = vi.fn(() => new Promise<void>(resolve => { release = resolve; })), attempt = { current: false };
    const first = startSignInOnce(attempt, start);
    expect(await startSignInOnce(attempt, start)).toBe(false);
    release();
    expect(await first).toBe(true);
    expect(await startSignInOnce(attempt, start)).toBe(false);
    expect(start).toHaveBeenCalledTimes(1);
    const retry = { current: false };
    await expect(startSignInOnce(retry, async () => { throw new Error("Start unavailable"); })).rejects.toThrow();
    expect(await startSignInOnce(retry, async () => {})).toBe(true);
  });
  it.each([null, "https://elsewhere.example", "//elsewhere.example", "/\\elsewhere.example", "javascript:alert(1)"])("keeps %s on the console origin", value => {
    expect(safeReturnPath(value, "https://console.example")).toBe("/");
  });
  it("preserves a bookmarked review path, query and fragment", () => {
    expect(safeReturnPath("/execute?review=review%3A1#evidence", "https://console.example")).toBe("/execute?review=review%3A1#evidence");
  });
  it("captures the complete bookmarked destination before starting sign-in", () => {
    const bookmark = new URL("https://console.example/releases?view=harnesses&harness=identity#ownership");
    expect(safeReturnPath(signInReturnPath(bookmark), bookmark.origin)).toBe("/releases?view=harnesses&harness=identity#ownership");
  });
});
describe("principal-bound query state", () => {
  it("clears the selected workspace synchronously before cache notifications can display sign-in", () => {
    const storage = new Map([["aigp.console.scope", "application:private"], ["aigp.console.access_token", "legacy-token"],
      ["oidc.user:issuer:client", "provider-credentials"], ["aigp.console.pending:request", "unconfirmed-work"]]);
    vi.stubGlobal("sessionStorage", {
      removeItem: (key: string) => storage.delete(key),
      getItem: (key: string) => storage.get(key) ?? null,
    });
    const client = new QueryClient(), epoch = { current: 0 }, origin = captureSessionOrigin(epoch);
    const clear = client.clear.bind(client);
    vi.spyOn(client, "clear").mockImplementation(() => {
      expect(storage.has("aigp.console.scope")).toBe(false);
      expect(storage.has("aigp.console.access_token")).toBe(false);
      expect(origin()).toBe(false);
      clear();
    });
    endSessionQueries(client, epoch);
    expect(storage.get("oidc.user:issuer:client")).toBe("provider-credentials");
    expect(storage.get("aigp.console.pending:request")).toBe("unconfirmed-work");
  });
  it("removes every prior principal cache entry when the authenticated subject changes", () => {
    const client = new QueryClient();
    client.setQueryData(["session"], { subject: "admin:first", actions: ["*"] });
    client.setQueryData(["scopes"], [{ safe_ref: "application:private" }]);
    client.setQueryData(["systems"], [{ system_ref: "system:private" }]);
    refreshSessionQueries(client, "issuer:client:admin:first", "issuer:client:observer:second", { current: 0 });
    expect(client.getQueryCache().getAll()).toHaveLength(0);
  });
  it("refreshes grants and scopes during same-subject renewal without discarding workspace data", () => {
    const client = new QueryClient();
    client.setQueryData(["session"], { subject: "builder:first" });
    client.setQueryData(["scopes"], [{ safe_ref: "application:first" }]);
    const system = { system_ref: "system:first" };
    client.setQueryData(["systems"], [system]);
    const epoch = { current: 0 }, origin = captureSessionOrigin(epoch);
    refreshSessionQueries(client, "issuer:client:builder:first", "issuer:client:builder:first", epoch);
    expect(client.getQueryState(["session"])?.isInvalidated).toBe(true);
    expect(client.getQueryState(["scopes"])?.isInvalidated).toBe(true);
    expect(client.getQueryData(["systems"])).toEqual([system]);
    expect(client.getQueryState(["systems"])?.isInvalidated).toBe(false);
    expect(origin()).toBe(true);
  });
  it.each(["new subject", "session ending"])("blocks an old held mutation from restoring cached private data after %s, before React unmount", async transition => {
    const client = new QueryClient(), epoch = { current: 0 };
    const isCurrentSession = captureSessionOrigin(epoch);
    client.setQueryData(["session"], { subject: "admin:first" });
    client.setQueryData(["retention"], { preview_digest: "old-preview" });
    let release!: (result: unknown) => void;
    let observe!: () => void;
    const dispatched = new Promise<void>(resolve => { observe = resolve; });
    let successes = 0;
    const observer = new MutationObserver(client, {
      mutationFn: () => new Promise(resolve => { release = resolve; observe(); }),
      onSuccess: result => {
        successes++;
        // Deliberately model the pre-unmount window: the component is mounted.
        if (isCurrentSession()) client.setQueryData(["retention"], result);
      },
    });
    const unsubscribe = observer.subscribe(() => {});
    const request = observer.mutate();
    await dispatched;
    if (transition === "new subject")
      refreshSessionQueries(client, "issuer:client:admin:first", "issuer:client:observer:second", epoch);
    else endSessionQueries(client, epoch);
    expect(isCurrentSession()).toBe(false);
    expect(client.getQueryCache().getAll()).toHaveLength(0);
    const freshPreview = { preview_digest: "new-principal-preview" };
    if (transition === "new subject") {
      client.setQueryData(["session"], { subject: "observer:second" });
      client.setQueryData(["retention"], freshPreview);
    }
    release({ preview_digest: "old-principal-response", items: [{ ref: "candidate:private-old-principal" }] });
    await request;
    expect(successes).toBe(1); // Clearing the client does not cancel onSuccess.
    expect(client.getQueryData(["retention"])).toEqual(transition === "new subject" ? freshPreview : undefined);
    expect(client.getQueryCache().getAll()).toHaveLength(transition === "new subject" ? 2 : 0);
    unsubscribe();
  });
});
describe("runtime sign-in configuration", () => {
  it.each([null, {}, { version: "1", mode: "oidc" }, { version: "1", mode: "oidc", authority: "http://issuer.example", clientId: "public" }])("rejects incomplete or insecure %s", value => {
    expect(() => validateRuntimeConfig(value)).toThrow();
  });
  it("accepts complete HTTPS public-client configuration", () => {
    expect(validateRuntimeConfig({ version: "0.2.1", mode: "oidc", authority: "https://issuer.example", clientId: "public" }).mode).toBe("oidc");
  });
});
