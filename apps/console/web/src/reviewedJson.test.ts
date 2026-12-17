import { describe, expect, it } from "vitest";
import { parseReviewedJson, parseReviewedObject } from "./reviewedJson";

describe("reviewed JSON inputs", () => {
  it("preserves nested values and treats prototype names as ordinary data", () => {
    const parsed = parseReviewedObject('{"__proto__":{"allowed":false},"nested":[null,true,0,-0.25,"\\ud83d\\ude00"]}');
    expect(Object.getPrototypeOf(parsed)).toBe(Object.prototype);
    expect(Object.hasOwn(parsed, "__proto__")).toBe(true);
    expect(JSON.stringify(parsed)).toBe('{"__proto__":{"allowed":false},"nested":[null,true,0,-0.25,"😀"]}');
  });
  it.each([
    '{"approval":true,"approval":false}',
    '{"approval":true,"\\u0061pproval":false}',
    '{"nested":{"a":1,"a":2}}',
    '{"n":1e400}', '{"n":9007199254740993}',
    '{"s":"\\ud800"}', '{"s":"\\udc00"}',
    '{"s":"line\nbreak"}', '{"s":"\\x00"}',
    '{"a":1,}', '[1,,2]', '{"n":01}', '{"n":NaN}',
    '{} true', '', '"unfinished',
  ])("rejects an input that serialization could otherwise corrupt: %s", text => {
    expect(() => parseReviewedJson(text)).toThrow();
  });
  it("requires an object for command payloads", () => {
    expect(() => parseReviewedObject("[]")).toThrow("JSON object");
    expect(() => parseReviewedObject("null")).toThrow("JSON object");
  });
  it("bounds deeply nested and oversized input", () => {
    expect(() => parseReviewedJson("[".repeat(66) + "0" + "]".repeat(66))).toThrow("structural limit");
    expect(() => parseReviewedJson(JSON.stringify("a".repeat(1_048_576)))).toThrow("1 MiB");
  });
});
