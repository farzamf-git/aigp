import { afterEach, beforeEach, vi } from "vitest";

// F9.2: unit tests never reach the network. A test that needs fetch stubs it with vi.stubGlobal.
export function deniedFetch(input: unknown): never {
  throw new Error(`network access in a unit test (${String(input)}); stub fetch with vi.stubGlobal`);
}

beforeEach(() => {
  vi.stubGlobal("fetch", deniedFetch);
  // F9.4: tests run in random order, so no test may see another test's stored state.
  globalThis.localStorage?.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});
