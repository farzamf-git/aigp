import { describe, expect, it } from "vitest";

describe("unit-test network fence (F9.2)", () => {
  it("refuses fetch unless the test stubs it", () => {
    expect(() => fetch("https://example.invalid/")).toThrow(/network access in a unit test/);
  });
});
