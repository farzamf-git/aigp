import { afterEach, expect, it, vi } from "vitest";
import { RequestAdmission } from "./requestAdmission";

afterEach(() => { vi.useRealTimers(); });
function held<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}
it("bounds waiting capacity, expires unsent work, and releases errors without replay", async () => {
  vi.useFakeTimers();
  const queue = new RequestAdmission(1, 10, 100), active = held<void>(), waiting = vi.fn();
  const first = queue.run(() => active.promise, () => true);
  await Promise.resolve();
  const next = queue.run(waiting, () => true).catch(error => error);
  await expect(queue.run(async () => {}, () => true)).rejects.toThrow("busy");
  await vi.advanceTimersByTimeAsync(11);
  expect(await next).toBeInstanceOf(Error);
  expect(waiting).not.toHaveBeenCalled();
  active.resolve();
  await first;
  const failed = vi.fn(async () => { throw new Error("Unknown result"); });
  await expect(queue.run(failed, () => true)).rejects.toThrow("Unknown result");
  await expect(queue.run(async () => "next", () => true)).resolves.toBe("next");
  expect(failed).toHaveBeenCalledTimes(1);
});
it("rechecks queued identity and never dispatches cancelled waiting requests", async () => {
  const queue = new RequestAdmission(), active = held<void>(), stale = vi.fn(), cancelled = vi.fn();
  let current = true;
  const first = queue.run(() => active.promise, () => true);
  await Promise.resolve();
  const second = queue.run(stale, () => current).catch(error => error);
  const controller = new AbortController();
  const third = queue.run(cancelled, () => true, controller.signal).catch(error => error);
  current = false;
  controller.abort();
  active.resolve();
  await first;
  expect(await second).toBeInstanceOf(Error);
  expect(await third).toBeInstanceOf(Error);
  expect(stale).not.toHaveBeenCalled();
  expect(cancelled).not.toHaveBeenCalled();
});
it("aborts timed-out active work, then releases the slot without replaying its uncertain result", async () => {
  vi.useFakeTimers();
  const queue = new RequestAdmission(2, 100, 10), active = held<void>();
  const dispatch = vi.fn((_signal: AbortSignal) => active.promise);
  const first = queue.run(dispatch, () => true).catch(error => error);
  const next = queue.run(async () => "next", () => true);
  await vi.advanceTimersByTimeAsync(11);
  expect(await first).toMatchObject({ message: "The request timed out. Its result is unconfirmed." });
  expect(dispatch.mock.calls[0][0].aborted).toBe(true);
  expect(await next).toBe("next");
  active.resolve();
  await Promise.resolve();
  expect(dispatch).toHaveBeenCalledTimes(1);
});
