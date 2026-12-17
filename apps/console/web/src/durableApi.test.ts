// Unit tests for durableApi: rollback sends no attempt (the server assigns it) and replays an unconfirmed send.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { configureMutationIdentity, configureTokenProvider, invalidateSessionRequests } from "./api";
import { rollbackHookup } from "./durableApi";

const pending = new Map<string, string>();
beforeEach(() => {
  pending.clear();
  vi.stubGlobal("sessionStorage", { getItem: (key: string) => pending.get(key) ?? null,
    setItem: (key: string, value: string) => pending.set(key, value), removeItem: (key: string) => pending.delete(key) });
  configureMutationIdentity("issuer:fixture/client:fixture/actor:1");
  configureTokenProvider(async () => "opaque-test-token");
});
afterEach(() => { invalidateSessionRequests(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe("hook-up rollback", () => {
  it("sends no attempt_seq (the server assigns it) and retries an unconfirmed rollback with the same key", async () => {
    const view = { hookup_ref: "hookup:uc:dev:58", attempt_seq: 58, rollback_of: "hookup:uc:dev:57" };
    const fetcher = vi.fn().mockRejectedValueOnce(new TypeError("Unknown delivery"))
      .mockResolvedValueOnce(new Response(JSON.stringify(view), { status: 201, headers: { "content-type": "application/json" } }));
    vi.stubGlobal("fetch", fetcher);
    await expect(rollbackHookup("hookup:uc:dev:57")).rejects.toThrow("Unknown delivery");
    expect(await rollbackHookup("hookup:uc:dev:57")).toEqual(view);
    const [first, second] = fetcher.mock.calls;
    expect(first[0]).toContain("/v1/execute/hookups/hookup%3Auc%3Adev%3A57/rollback");
    expect(first[1]).toMatchObject({ method: "POST" });
    expect(first[1].body).toBeUndefined();
    const key = (call: typeof first) => new Headers(call[1].headers).get("Idempotency-Key");
    expect(key(first)).toBeTruthy();
    expect(key(second)).toBe(key(first));
  });
});
