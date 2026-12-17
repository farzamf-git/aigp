import { describe, expect, it } from "vitest";
import { buildStarterFiles, editableStarterFiles } from "./buildBundle";
import type { AgenticSystem } from "./api";
import type { BuildSetup } from "./contracts.generated";

const system = {
  system_ref: "system:finance", application_ref: "application:finance",
  control_profile_ref: "control:enterprise@7", control_profile_digest: "sha256:bound",
  evaluation_profile_refs: ["evaluation:finance@2"],
} as AgenticSystem;
const setup = {
  system_ref: system.system_ref, application_ref: system.application_ref,
  sdk_ref: "sdk:aigp@0.2.1", runtime_ref: "runtime:python@1",
  required_gate_refs: ["gate:contracts@1", "gate:security@1"],
  evaluation_profile_refs: ["evaluation:finance@2"], digest: "sha256:setup",
} as BuildSetup;

describe("downloaded enterprise starter files", () => {
  it("keeps immutable composition and selected CI obligations with the local starter", () => {
    const files = buildStarterFiles(system, setup);
    expect(JSON.parse(files["system-manifest.json"])).toEqual(system);
    expect(JSON.parse(files["control-binding.json"])).toEqual({
      profile_ref: system.control_profile_ref, digest: system.control_profile_digest,
    });
    expect(JSON.parse(files["ci-requirements.json"])).toEqual({
      setup_digest: setup.digest, required_gate_refs: setup.required_gate_refs,
      evaluation_profile_refs: setup.evaluation_profile_refs,
      evidence_status: "requires-exact-source-and-setup-evidence",
    });
    expect(files["requirements.txt"]).toContain("aigp-agentic-harness==0.2.1\n");
    expect(editableStarterFiles).not.toContain("control-binding.json");
  });
  it("leaves missing or unsupported SDK references unresolved rather than inserting an installation command", () => {
    for (const sdk_ref of ["sdk:other@2", "sdk:aigp@0.2.1\nmalicious-package", "sdk:aigp@latest"]) {
      expect(buildStarterFiles(system, { ...setup, sdk_ref })["requirements.txt"]).not.toContain("aigp-agentic-harness==");
    }
    const files = buildStarterFiles(system, null);
    expect(files["delivery-setup.json"]).toBe("null");
    expect(files["runtime_adapter.py"]).toContain("raise NotImplementedError");
    expect(files["app.py"]).toContain('"execution_status"] = "adopter-wiring-required"');
    expect(files["README.md"]).toMatch(/not\s+included in an existing signed candidate/);
  });
  it("maps tool bindings, authorized execution routes and immutable gateway inheritance to real AIGP owners", () => {
    const map = JSON.parse(buildStarterFiles(system, setup)["aigp-source-map.json"]);
    expect(map.contracts.find((item: { owner_type: string }) => item.owner_type === "AgentBinding").tool_binding).toBe("capability_refs");
    expect(map.contracts.find((item: { owner_type: string }) => item.owner_type === "SystemEdge").sdk_source).toBe("sdk/runtime/src/agentic_harness/execution/orchestration/definitions/step.py");
    expect(map.universal_integration.gateway).toMatchObject({ inherited: true, editable_by_build: false });
    expect(map.delivery_flow).toContain("Nominate candidate and target");
    expect(map.source_submission).toContain("fresh source-bound certification");
    expect(editableStarterFiles).not.toContain("aigp-source-map.json");
  });
  it("includes reviewed owner SDK receipts without manufacturing configuration or directory records", () => {
    const record = {
      application_ref: system.application_ref, capability: "gateway", version: 3,
      configuration: { name: "enterprise" }, digest: "sha256:owner", updated_at: "2026-10-20T00:00:00Z", updated_by_ref: "owner:admin",
    };
    const receipt = JSON.parse(buildStarterFiles(system, setup, {
      owner_configuration_digest: "sha256:config", reviewed_owner_configurations: { gateway: record },
    })["owner-configurations.json"]);
    expect(receipt.owner_configuration_digest).toBe("sha256:config");
    expect(receipt.reviewed_owner_configurations.gateway).toEqual(record);
    expect(receipt.effect).toContain("provider application requires");
    expect(JSON.parse(buildStarterFiles(system, setup)["owner-configurations.json"]).reviewed_owner_configurations).toEqual({});
    expect(editableStarterFiles).not.toContain("owner-configurations.json");
  });
});
