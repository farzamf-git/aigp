import type { AgenticSystem } from "./api";
import type { BuildSetup, BuildSetupProjection } from "./contracts.generated";

/** Files are local scaffolding. They are never substituted for a signed CI artifact. */
export function buildStarterFiles(system: AgenticSystem, setup: BuildSetup | null, ownerIntent?: Pick<BuildSetupProjection, "owner_configuration_digest" | "reviewed_owner_configurations">) {
  const version = /^sdk:aigp(?:-python)?@(\d+\.\d+\.\d+)$/.exec(setup?.sdk_ref ?? "")?.[1];
  const selected = ["orchestration", ...(system.evaluation_profile_refs.length ? ["evaluation"] : [])];
  return {
    "app.py": `"""Inspect the selected AIGP composition locally; this does not execute or deploy agents."""
import json
from pathlib import Path

from agentic_harness.core import HarnessApplication, HarnessComposition, build_profile

ROOT = Path(__file__).resolve().parent

def inspect_composition():
    system = json.loads((ROOT / "system-manifest.json").read_text(encoding="utf-8"))
    setup = json.loads((ROOT / "delivery-setup.json").read_text(encoding="utf-8"))
    binding = json.loads((ROOT / "control-binding.json").read_text(encoding="utf-8"))
    if not isinstance(setup, dict):
        raise RuntimeError("Apply a registered delivery setup in Build before continuing.")
    if setup["system_ref"] != system["system_ref"] or setup["application_ref"] != system["application_ref"]:
        raise RuntimeError("Delivery setup and system must belong to the same application and system.")
    if binding != {"profile_ref": system["control_profile_ref"], "digest": system["control_profile_digest"]}:
        raise RuntimeError("Universal Control binding changed. Obtain a fresh reviewed bundle.")
    profile = build_profile(*${JSON.stringify(selected)}, name=system["system_ref"])
    application = HarnessApplication(application=system["application_ref"], profile=profile)
    application.require_ready()
    composition = HarnessComposition(application)
    report = application.manifest_v2(adoptions=tuple(
        composition.adoption(name) for name in profile.capability_names
    ))
    report["delivery_intent"] = {
        key: setup[key] for key in ("runtime_ref", "sdk_ref", "orchestration_ref", "identity_ref",
                                   "budget_profile_ref", "required_gate_refs", "evaluation_profile_refs")
    }
    report["execution_status"] = "adopter-wiring-required"
    return report

if __name__ == "__main__":
    print(json.dumps(inspect_composition(), indent=2))
`,
    "requirements.txt": version
      ? `# Install from your authorized AIGP package registry or verified local bundle.\naigp-agentic-harness==${version}\n`
      : "# No supported AIGP SDK version is selected. Apply a registered sdk:aigp@VERSION before installing.\n",
    "runtime_adapter.py": `"""Connect enterprise runtime, identity, policy, budget and telemetry adapters here.

The selected runtime is an intent reference, not a provider endpoint or authority.
Do not replace missing adapters with permissive implementations.
"""
from typing import Protocol

class RuntimeAdapter(Protocol):
    async def invoke(self, request: object, *, authorization: object, budget: object) -> object: ...

def create_runtime() -> RuntimeAdapter:
    raise NotImplementedError(
        "Wire the registered adopter runtime and its scoped identity, contracts, budget and telemetry."
    )
`,
    "README.md": `# ${system.system_ref}

Use case: ${setup?.use_case ?? "Apply a delivery setup first"}
Accountable owner: ${setup?.owner_ref ?? "Apply a delivery setup to assign the accountable owner"}

## Local composition inspection

Extract the files from the downloaded JSON bundle's generated_files object into one directory.
Create a Python 3.12+ virtual environment, install requirements.txt from your authorized AIGP
registry or verified SDK bundle, then run:

\`\`\`sh
python -m pip install -r requirements.txt
python app.py
\`\`\`

The entrypoint checks the application/system and Control bindings, loads the public AIGP SDK,
and reports installed composition and selected delivery intent. It does not assert configured,
wired, tested, live-certified or running adoption, and it does not invoke or deploy an agent.

## Complete the adopter wiring

Runtime: ${setup?.runtime_ref ?? "Unconfigured"}
Orchestration: ${setup?.orchestration_ref ?? "Unconfigured"}
Identity: ${setup?.identity_ref ?? "Unconfigured"}
Budget: ${setup?.budget_profile_ref ?? "No workload budget profile"}

Implement runtime_adapter.py against your enterprise's registered adapters. Resolve the manifest's
contracts, profiles, model requirements, policy and telemetry bindings. Keep universal controls
immutable and enforce authorization and budget on every invocation.

## Certification and deployment

ci-requirements.json lists the selected gates and evaluations. They require adopter CI evidence
bound to the applied setup and exact source/artifact. Starter-file edits are local and are not
included in an existing signed candidate. Submit the complete source through your enterprise's
CI integration before nomination. Only an authorized Operator can review, promote and execute
the resulting exact deployment plan in AIGP.

## AIGP source mapping

aigp-source-map.json maps every generated manifest section to its actual Console or
public SDK contract. Agent execution routes become SystemEdge records; tool references
remain AgentBinding.capability_refs. The inherited gateway is an enterprise integration,
not a new workload execution node or an editable universal Control field.

The saved manifest and applied delivery setup enter the adopter CI integration.
CI emits the signed artifact and exact source/asset evidence required for nomination.
The local Python starter remains a composition inspection and an adapter implementation
starting point. It is never silently substituted for that certified source artifact.
`,
    "system-manifest.json": JSON.stringify(system, null, 2),
    "delivery-setup.json": JSON.stringify(setup, null, 2),
    "control-binding.json": JSON.stringify({ profile_ref: system.control_profile_ref, digest: system.control_profile_digest }, null, 2),
    "owner-configurations.json": JSON.stringify({
      owner_configuration_digest: ownerIntent?.owner_configuration_digest ?? null,
      reviewed_owner_configurations: ownerIntent?.reviewed_owner_configurations ?? {},
      effect: "Reviewed configuration intent for exact certification; provider application requires registered adopter wiring and guarded deployment.",
    }, null, 2),
    "ci-requirements.json": JSON.stringify({
      setup_digest: setup?.digest ?? null,
      required_gate_refs: setup?.required_gate_refs ?? [],
      evaluation_profile_refs: setup?.evaluation_profile_refs ?? [],
      evidence_status: "requires-exact-source-and-setup-evidence",
    }, null, 2),
    "aigp-source-map.json": JSON.stringify({
      schema_version: "1.0",
      system_ref: system.system_ref,
      contracts: [
        { artifact: "system-manifest.json", owner_type: "AgenticSystemManifest", source: "apps/console/api/src/aigp_console_api/contracts.py", consumer: "POST /v1/build/systems", fields: ["agents", "edges", "entry_boundaries", "runtime_requirements", "evaluation_profile_refs", "output_contract_refs"] },
        { artifact: "system-manifest.json#agents", owner_type: "AgentBinding", source: "apps/console/api/src/aigp_console_api/contracts.py", tool_binding: "capability_refs", semantics: "Registered tool/capability references are resolved by the adopter; they are not invented execution nodes." },
        { artifact: "system-manifest.json#edges", owner_type: "SystemEdge", source: "apps/console/api/src/aigp_console_api/contracts.py", sdk_type: "Step", sdk_source: "sdk/runtime/src/agentic_harness/execution/orchestration/definitions/step.py", semantics: "The adopter compiles authorized routes and contracts into its versioned orchestration plan; bounded iteration and verifier rules must remain enforced." },
        { artifact: "control-binding.json", owner_type: "ControlProfileManifest", source: "sdk/runtime/src/agentic_harness/core/control_profiles.py", semantics: "Only immutable active profile reference and digest are included here; obtain the governed profile from the enterprise registry." },
        { artifact: "app.py", owner_type: "HarnessApplication / HarnessComposition / build_profile", source: "sdk/runtime/src/agentic_harness/core/__init__.py", semantics: "Public SDK inspection with dependency closure; installed does not assert wired, live-certified or running." },
        { artifact: "delivery-setup.json", owner_type: "BuildSetup", source: "apps/console/api/src/aigp_console_api/operations_contracts.py", consumer: "PUT /v1/build/systems/{system_ref}/setup", semantics: "Applied delivery intent is bound into certification and nomination." },
        { artifact: "ci-requirements.json", owner_type: "BuildSetupSnapshot", source: "apps/console/api/src/aigp_console_api/contracts.py", semantics: "Every selected gate and evaluation needs exact source/setup evidence before certification." },
        { artifact: "owner-configurations.json", owner_type: "ControlConfigurationRecord", source: "apps/console/api/src/aigp_console_api/control_configuration_contracts.py", consumer: "aigp_console_api.control_configuration.validate_certification_configuration", semantics: "Reviewed owner SDK parameters and digests are immutable certification inputs. This file excludes identity directory membership and credentials." },
      ],
      universal_integration: {
        gateway: { source: "sdk/runtime/src/agentic_harness/control_plane/gateway", inherited: true, editable_by_build: false },
        identity: { source: "sdk/runtime/src/agentic_harness/shared/identity", inherited: true, editable_by_build: false },
        registry: { source: "sdk/runtime/src/agentic_harness/control_plane/registry", inherited: true, editable_by_build: false },
      },
      delivery_flow: ["Save reviewed manifest", "Apply registered delivery setup", "Validate system", "Submit exact source through adopter CI", "Certify signed candidate with gates and evaluation evidence", "Nominate candidate and target", "Operator reviews promotion and exact deployment plan", "Operator executes and verifies provider outcome"],
      source_submission: "The adopter CI integration owns exact deployable source and asset assembly. Local editable starter files require fresh source-bound certification.",
    }, null, 2),
  };
}

export const editableStarterFiles = ["app.py", "runtime_adapter.py", "requirements.txt", "README.md"];
