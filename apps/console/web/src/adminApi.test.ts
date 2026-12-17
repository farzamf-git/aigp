import { describe, expect, it } from "vitest";
import { membershipChange } from "./adminApi";

describe("membershipChange", () => {
  it("sends only the groups that change", () => {
    expect(membershipChange(["console-builder", "spoke-a"], ["spoke-a", "spoke-b"])).toEqual({ add: ["spoke-b"], remove: ["console-builder"] });
    expect(membershipChange(["spoke-a"], ["spoke-a"])).toEqual({ add: [], remove: [] });
  });
});
