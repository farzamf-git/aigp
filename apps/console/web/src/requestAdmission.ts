export class RequestAdmissionError extends Error {}

type Entry = {
  execute: (signal: AbortSignal) => Promise<unknown>;
  current: () => boolean;
  resolve: (result: unknown) => void;
  reject: (reason: unknown) => void;
  signal?: AbortSignal;
  detach: () => void;
  waiting?: ReturnType<typeof setTimeout>;
  controller: AbortController;
};

function aborted(signal?: AbortSignal): unknown {
  return signal?.reason ?? new DOMException("The request was cancelled.", "AbortError");
}

/** One browser slot, held until the complete response is consumed.
 * It never retries a transport, including uncertain mutations.
 */
export class RequestAdmission {
  private queue: Entry[] = [];
  private active?: Entry;

  constructor(
    private readonly maxQueued = 32,
    private readonly maxWaitMs = 30_000,
    private readonly maxActiveMs = 30_000,
  ) {}

  run<T>(execute: (signal: AbortSignal) => Promise<T>, current: () => boolean, signal?: AbortSignal): Promise<T> {
    if (signal?.aborted) return Promise.reject(aborted(signal));
    if (!current()) return Promise.reject(new RequestAdmissionError("Your session changed. Sign in and try again."));
    if (this.active && this.queue.length >= this.maxQueued)
      return Promise.reject(new RequestAdmissionError("The console is busy. Wait briefly and try again."));
    return new Promise<T>((resolve, reject) => {
      const entry: Entry = {
        execute, current, resolve: result => resolve(result as T), reject,
        signal, controller: new AbortController(), detach: () => {},
      };
      const cancel = () => {
        if (this.active === entry) entry.controller.abort(aborted(signal));
        else this.remove(entry, aborted(signal));
      };
      signal?.addEventListener("abort", cancel, { once: true });
      entry.detach = () => signal?.removeEventListener("abort", cancel);
      if (this.active) entry.waiting = setTimeout(() => this.remove(entry,
        new RequestAdmissionError("The console is busy. The waiting request was not sent. Try again.")), this.maxWaitMs);
      this.queue.push(entry);
      this.pump();
    });
  }

  invalidate(reason = new RequestAdmissionError("Your session changed. Sign in and try again.")) {
    const queued = this.queue;
    this.queue = [];
    for (const entry of queued) {
      clearTimeout(entry.waiting);
      entry.detach();
      entry.reject(reason);
    }
    this.active?.controller.abort(reason);
  }

  private remove(entry: Entry, reason: unknown) {
    const index = this.queue.indexOf(entry);
    if (index < 0) return;
    this.queue.splice(index, 1);
    clearTimeout(entry.waiting);
    entry.detach();
    entry.reject(reason);
  }

  private pump() {
    if (this.active) return;
    const entry = this.queue.shift();
    if (!entry) return;
    clearTimeout(entry.waiting);
    if (entry.signal?.aborted || !entry.current()) {
      entry.detach();
      entry.reject(entry.signal?.aborted ? aborted(entry.signal)
        : new RequestAdmissionError("Your session changed. Sign in and try again."));
      this.pump();
      return;
    }
    this.active = entry;
    const deadline = setTimeout(() => entry.controller.abort(
      new RequestAdmissionError("The request timed out. Its result is unconfirmed.")), this.maxActiveMs);
    let removeAbort = () => {};
    const cancellation = new Promise<never>((_resolve, reject) => {
      const cancel = () => reject(aborted(entry.controller.signal));
      entry.controller.signal.addEventListener("abort", cancel, { once: true });
      removeAbort = () => entry.controller.signal.removeEventListener("abort", cancel);
    });
    const operation = Promise.resolve().then(() => {
      entry.controller.signal.throwIfAborted();
      if (!entry.current()) throw new RequestAdmissionError("Your session changed. Sign in and try again.");
      return entry.execute(entry.controller.signal);
    });
    void Promise.race([operation, cancellation]).then(entry.resolve, entry.reject).finally(() => {
      clearTimeout(deadline);
      removeAbort();
      entry.detach();
      this.active = undefined;
      this.pump();
    });
  }
}
