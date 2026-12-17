import { describe, expect, it } from "vitest";
import type { ScopeRef } from "./api";
import { applicationEnvironment, uniqueScopeRefs, workspaceOptions } from "./workspaceModel";

const scope = (safe_ref: string, scope_type: ScopeRef["scope_type"], changes: Partial<ScopeRef> = {}): ScopeRef => ({
  safe_ref, scope_type, display_name: safe_ref, environment: "production", parent_ref: null,
  security_domain_ref: "security:enterprise", ...changes,
});

describe("workspace identity and environment relationships", () => {
  it("prioritizes the explicit parent over an earlier environment with the same name", () => {
    const earlier = scope("environment:another", "environment");
    const parent = scope("environment:assigned", "environment");
    const application = scope("application:assigned", "application", { parent_ref: parent.safe_ref });
    expect(applicationEnvironment([earlier, parent, application], application)).toBe(parent);
    expect(workspaceOptions([earlier, parent, application])).toEqual([
      { value: application.safe_ref, label: application.display_name, description: parent.display_name },
      { value: earlier.safe_ref, label: `${earlier.display_name} — environment`, description: "No application assigned" },
    ]);
  });
  it("supports a unique environment reference or name without inventing an ambiguous or absent assignment", () => {
    const first = scope("environment:first", "environment");
    const second = scope("environment:second", "environment");
    const application = scope("application:unassigned", "application");
    expect(applicationEnvironment([first], application)).toBe(first);
    expect(applicationEnvironment([first, second], application)).toBeUndefined();
    expect(applicationEnvironment([first, second], { ...application, environment: second.safe_ref })).toBe(second);
    expect(applicationEnvironment([first], { ...application, environment: null })).toBeUndefined();
    expect(applicationEnvironment([first], undefined)).toBeUndefined();
  });
  it("deduplicates scope identity without hiding independent environments that share a name", () => {
    const first = scope("environment:first", "environment");
    const second = scope("environment:second", "environment");
    const application = scope("application:first", "application", { parent_ref: first.safe_ref });
    const options = workspaceOptions([first, second, application, application]);
    expect(options.map(item => item.value)).toEqual([application.safe_ref, second.safe_ref]);
  });
  it("withholds conflicting scope descriptors from both selection and environment resolution", () => {
    const environment = scope("environment:first", "environment");
    const conflicting = { ...environment, security_domain_ref: "security:foreign" };
    const application = scope("application:first", "application", { parent_ref: environment.safe_ref });
    expect(uniqueScopeRefs([environment, conflicting, application])).toEqual([application]);
    expect(applicationEnvironment([environment, conflicting], application)).toBeUndefined();
    expect(workspaceOptions([environment, conflicting, application])).toEqual([
      { value: application.safe_ref, label: application.display_name, description: "production" },
    ]);
  });
  it("does not join a foreign domain or substitute a legacy name for an allocated environment", () => {
    const foreign = scope("environment:first", "environment", { security_domain_ref: "security:foreign" });
    const application = scope("application:first", "application", { parent_ref: foreign.safe_ref });
    expect(applicationEnvironment([foreign], application)).toBeUndefined();
    const own = scope("environment:own", "environment");
    const allocated = { ...application, application_ref: "application:canonical", environment_ref: own.safe_ref };
    expect(applicationEnvironment([foreign, own], allocated)).toBe(own);
    expect(applicationEnvironment([foreign], allocated)).toBeUndefined();
  });
});
