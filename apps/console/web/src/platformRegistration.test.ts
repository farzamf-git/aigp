import { describe, expect, it } from "vitest";
import { registrationSelection } from "./PlatformRegistration";

describe("approved platform registration input", () => {
  it("retains exact selected references without adding provider effects", () => {
    expect(registrationSelection('{"service_refs":["service:gateway","service:registry"]}', ["service:gateway", "service:registry"])).toEqual({
      service_refs: ["service:gateway", "service:registry"],
    });
  });
  it("rejects unapproved, repeated, empty or actor-controlled input", () => {
    for (const value of [
      '{"service_refs":["service:other"]}', '{"service_refs":["service:gateway","service:gateway"]}',
      '{"service_refs":[]}', '{"service_refs":["service:gateway"],"actor":"admin"}',
      '{"service_refs":["service:gateway"],"runtime_status":"running"}', '{"service_refs":[true]}',
    ]) expect(() => registrationSelection(value, ["service:gateway"])).toThrow();
  });
});
