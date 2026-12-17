"""Deterministic bounded rendering; no shell, network, imports or plugins.

Publisher files remain literal. Parameters are serialized into JSON rather than
interpolated into code, so template content cannot execute during generation.
The application owns edits. Normal CI and Execute still own deployment.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import Field, JsonValue, field_validator, model_validator

from agentic_harness.control_plane.registry.marketplace import AdapterFeatures, AssetManifest
from agentic_harness.shared.contracts import ImmutableSchema

Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
Ref = Annotated[str, Field(min_length=1, max_length=512, pattern=r"^[A-Za-z0-9_.:/@+-]+$")]


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def digest(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


def safe_path(value: str) -> str:
    path = PurePosixPath(value)
    reserved = {"con", "prn", "aux", "nul", *(f"com{index}" for index in range(1, 10)), *(f"lpt{index}" for index in range(1, 10))}
    if (not value or len(value) > 256 or "\\" in value or "\x00" in value
            or value != str(path) or path.is_absolute() or ".." in path.parts
            or any(part.startswith(".") for part in path.parts)
            or any(part.endswith(".") or part.split(".", 1)[0].casefold() in reserved for part in path.parts)
            or any(not all(c.isascii() and (c.isalnum() or c in "_-.") for c in part) for part in path.parts)):
        raise ValueError("Generated paths must be relative, normalized and free of hidden/traversal segments")
    return value


class TemplateFile(ImmutableSchema):
    path: str
    content: str = Field(max_length=131_072)

    @field_validator("path")
    @classmethod
    def path_safe(cls, value):
        return safe_path(value)


class TemplateDocument(ImmutableSchema):
    schema_version: Literal["aigp.development.template.v1"] = "aigp.development.template.v1"
    files: tuple[TemplateFile, ...] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def bounded_unique(self):
        paths = [item.path.casefold() for item in self.files]
        if len(paths) != len(set(paths)):
            raise ValueError("Template file paths must be unique")
        if any(first != second and second.startswith(first + "/") for first in paths for second in paths):
            raise ValueError("Template files cannot overlap directory paths")
        if sum(len(item.content.encode()) for item in self.files) > 524_288:
            raise ValueError("Template exceeds the bounded renderer size")
        return self


class InheritedControls(ImmutableSchema):
    control_profile_ref: Ref
    control_profile_digest: Digest
    governance_digest: Digest
    owner_configuration_digest: Digest | None = None
    identity_ref: Ref
    gateway_ref: Ref
    registry_ref: Ref
    policy_refs: tuple[Ref, ...] = Field(min_length=1)
    contract_refs: tuple[Ref, ...] = Field(min_length=1)
    configuration_ref: Ref
    observability_ref: Ref
    finops_ref: Ref
    required_gate_refs: tuple[Ref, ...] = Field(min_length=1)


class GenerationSpec(ImmutableSchema):
    schema_version: Literal["aigp.development.request.v1"] = "aigp.development.request.v1"
    project_name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")
    application_ref: str = Field(pattern=r"^application:[A-Za-z0-9_.:-]+$")
    environment_ref: str = Field(pattern=r"^environment:[A-Za-z0-9_.:-]+$")
    system_ref: Ref
    scope_ref: Ref
    sdk_release: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")
    runtime_ref: Ref
    orchestration_ref: Ref
    adapter: AdapterFeatures
    inherited: InheritedControls
    evaluation_refs: tuple[Ref, ...] = ()
    parameters: dict[str, JsonValue] = Field(default_factory=dict)
    binding_refs: dict[str, Ref]
    input_contract_ref: Ref
    output_contract_ref: Ref
    identity_delegation_ref: Ref | None = None
    budget_profile_ref: Ref | None = None
    durable_binding_ref: Ref | None = None
    hitl_binding_ref: Ref | None = None

    @model_validator(mode="after")
    def bound_shared_services(self):
        expected = {
            "identity": self.inherited.identity_ref, "gateway": self.inherited.gateway_ref,
            "registry": self.inherited.registry_ref, "observability": self.inherited.observability_ref,
            "finops": self.inherited.finops_ref, "configuration": self.inherited.configuration_ref,
        }
        if any(self.binding_refs.get(key) != value for key, value in expected.items()):
            raise ValueError("Shared service bindings must equal the inherited Control bindings")
        if len(self.parameters) > 32 or len(canonical(self.parameters)) > 16_384:
            raise ValueError("Parameters exceed the bounded non-secret input contract")
        return self


class LockedAsset(ImmutableSchema):
    manifest: AssetManifest
    manifest_digest: Digest
    artifact: TemplateDocument

    @model_validator(mode="after")
    def content_binding(self):
        raw = canonical(self.artifact.model_dump(mode="json"))
        if digest(raw) != self.manifest.artifact.digest or len(raw) != self.manifest.artifact.size_bytes:
            raise ValueError("Template bytes differ from the exact approved artifact")
        if digest(canonical(self.manifest.model_dump(mode="json"))) != self.manifest_digest:
            raise ValueError("Asset manifest differs from the dependency lock")
        return self


class GeneratedBundle(ImmutableSchema):
    schema_version: Literal["aigp.development.bundle.v1"] = "aigp.development.bundle.v1"
    renderer_ref: Literal["renderer:aigp-static-json@1"] = "renderer:aigp-static-json@1"
    input_digest: Digest
    asset_lock: tuple[dict[str, str], ...]
    files: tuple[TemplateFile, ...]
    file_digests: dict[str, Digest]
    bundle_digest: Digest


APP_SOURCE = '''"""Application-owned composition; provide implementations through approved ports."""
from collections.abc import Callable
from typing import Any

from agentic_harness.shared.contracts import ImmutableSchema


class Request(ImmutableSchema):
    request_ref: str


class Result(ImmutableSchema):
    request_ref: str
    outcome: str


def compose(governed_call: Callable[[Request], Result]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    # The application supplies the admitted identity/policy/contracts/routes/
    # budget/telemetry boundary. This skeleton deliberately has no provider client.
    def invoke(payload: dict[str, Any]) -> dict[str, Any]:
        request = Request.model_validate(payload)
        result = Result.model_validate(governed_call(request))
        return result.model_dump(mode="json")
    return invoke
'''


def adapter_source(framework: str) -> str:
    if framework == "sdk_callable":
        return "from application import compose\n\n\ndef wire(governed_call):\n    return compose(governed_call)\n"
    if framework == "strands_tools":
        return '''from strands import tool
from application import compose


def wire(governed_call):
    invoke = compose(governed_call)

    @tool
    def governed_request(request_ref: str) -> dict:
        """Invoke the application through its admitted AIGP boundary."""
        return invoke({"request_ref": request_ref})
    return governed_request
'''
    if framework == "langgraph_node":
        return '''from typing import TypedDict
from langgraph.graph import END, START, StateGraph
from application import compose


class State(TypedDict):
    request_ref: str
    outcome: str


def wire(governed_call):
    invoke = compose(governed_call)
    graph = StateGraph(State)
    graph.add_node("governed", lambda state: invoke({"request_ref": state["request_ref"]}))
    graph.add_edge(START, "governed")
    graph.add_edge("governed", END)
    return graph.compile()
'''
    raise ValueError("This adapter has no approved static renderer")


def _validate_parameters(manifest, values):
    declarations = {item.name: item for item in manifest.parameters}
    if set(values) - set(declarations):
        raise ValueError("Parameters contain undeclared fields")
    for name, declaration in declarations.items():
        if name not in values:
            if declaration.required:
                raise ValueError(f"Required parameter {name} is missing")
            continue
        value = values[name]
        expected = {"string": str, "integer": int, "boolean": bool}[declaration.type]
        if type(value) is not expected:
            raise ValueError(f"Parameter {name} has the wrong type")
        if isinstance(value, str) and len(value) > declaration.max_length:
            raise ValueError(f"Parameter {name} exceeds its length limit")
        if declaration.allowed_values and value not in declaration.allowed_values:
            raise ValueError(f"Parameter {name} is outside the approved choices")
        # Inputs are public metadata. Credentials belong in the application's
        # referenced secret provider, never in a generated bundle.
        if any(word in name.lower() for word in ("password", "token", "secret", "credential")):
            raise ValueError("Credential parameters are not supported; use binding references")


def generate(spec: GenerationSpec, assets: tuple[LockedAsset, ...]) -> GeneratedBundle:
    if not assets or len(assets) > 32:
        raise ValueError("Select a bounded, exact asset dependency closure")
    by_key = {(item.manifest.asset_ref, item.manifest.version): item for item in assets}
    if len(by_key) != len(assets):
        raise ValueError("The dependency closure contains duplicate versions")
    versions = [item.manifest.asset_ref for item in assets]
    if len(versions) != len(set(versions)):
        raise ValueError("A project cannot resolve conflicting versions of one asset")
    visiting, visited = set(), set()

    def visit(key):
        if key in visiting:
            raise ValueError("Asset dependency cycle")
        if key in visited:
            return
        visiting.add(key)
        for dependency in by_key[key].manifest.dependencies:
            target = (dependency.asset_ref, dependency.version)
            if target not in by_key:
                if dependency.optional:
                    continue
                raise ValueError("Required dependency is missing")
            if by_key[target].manifest_digest != dependency.manifest_digest:
                raise ValueError("Dependency digest differs from the approved manifest")
            visit(target)
        visiting.remove(key)
        visited.add(key)

    for key in by_key:
        visit(key)
    for item in assets:
        manifest = item.manifest
        compatibility = manifest.compatibility
        if (spec.sdk_release not in compatibility.sdk_releases
                or spec.runtime_ref not in compatibility.runtime_refs
                or spec.orchestration_ref not in compatibility.orchestration_refs
                or spec.adapter.adapter_ref not in compatibility.adapter_refs):
            raise ValueError("The selected SDK/runtime/orchestration/adapter combination is unsupported")
        if compatibility.provider_refs and spec.binding_refs.get("provider") not in compatibility.provider_refs:
            raise ValueError("The asset requires an explicitly registered provider compatibility binding")
        if not set(manifest.required_binding_kinds).issubset(spec.binding_refs):
            raise ValueError("Required capability bindings are missing")
        if any(ref.removeprefix("capability:") not in spec.binding_refs for ref in manifest.required_capabilities):
            raise ValueError("Required capability has no registered application binding")
        if "schema:aigp.development.request.v1" not in compatibility.contract_schema_refs:
            raise ValueError("The template does not support the registered generator contract schema")
        if not set(manifest.required_gate_refs).issubset(set(spec.inherited.required_gate_refs) | set(spec.evaluation_refs)):
            raise ValueError("Template gates cannot remove or bypass inherited CI/evaluation gates")
    _validate_parameters(assets[0].manifest, spec.parameters)
    lock = tuple({
        "asset_ref": item.manifest.asset_ref, "version": item.manifest.version,
        "manifest_digest": item.manifest_digest, "artifact_digest": item.manifest.artifact.digest,
        "publisher_ref": item.manifest.publisher_ref, "signature_ref": item.manifest.provenance.signature_ref,
        "source_revision": item.manifest.provenance.source_revision,
    } for item in sorted(assets, key=lambda item: (item.manifest.asset_ref, item.manifest.version)))
    inputs = spec.model_dump(mode="json")
    packages = [f"aigp-agentic-harness=={spec.sdk_release}", *spec.adapter.required_packages]
    if any("==" not in package or any(char in package for char in " \n/\\;&") for package in packages):
        raise ValueError("Generated dependencies require exact package pins")
    files = {
        "application.py": APP_SOURCE,
        "adapter.py": adapter_source(spec.adapter.framework),
        "requirements.txt": "\n".join(packages) + "\n",
        "aigp-project.json": canonical(inputs).decode() + "\n",
        "aigp-dependencies.lock.json": canonical({"schema_version": "aigp.development.lock.v1", "assets": lock, "packages": packages}).decode() + "\n",
        "contracts.json": canonical({"input_contract_ref": spec.input_contract_ref, "output_contract_ref": spec.output_contract_ref}).decode() + "\n",
        "ci.json": canonical({"required_gate_refs": spec.inherited.required_gate_refs, "evaluation_refs": spec.evaluation_refs, "execution": "application-owned local CI; never auto-deploy"}).decode() + "\n",
        "onboarding-inputs.json": canonical({"application_ref": spec.application_ref, "environment": spec.environment_ref, "binding_refs": spec.binding_refs, "project_inputs_ref": "aigp-project.json", "next_step": "Use the existing scoped onboarding draft contract; this document is not an admission grant."}).decode() + "\n",
        "deployment-inputs.json": canonical({"system_ref": spec.system_ref, "runtime_ref": spec.runtime_ref, "orchestration_ref": spec.orchestration_ref, "durable_binding_ref": spec.durable_binding_ref, "hitl_binding_ref": spec.hitl_binding_ref, "authority": "Existing certified candidate / nomination / Execute required"}).decode() + "\n",
        "README.md": "# Application-owned AIGP project\n\nReview and edit the source and referenced owner contracts. Implement the admitted governed boundary before use. Install exact dependencies, run the required local CI/evaluations, bind the edited source revision, and nominate through Build. Deployment requires Operator approval and independent verification. No credentials, runtime service, model client or implicit deployment is created.\n",
    }
    for index, item in enumerate(assets):
        for file in item.artifact.files:
            path = f"components/asset_{index}/{safe_path(file.path)}"
            files[path] = file.content
    if len(files) > 256 or sum(len(content.encode()) for content in files.values()) > 2_097_152:
        raise ValueError("Generated bundle exceeds its bounded file budget")
    ordered = tuple(TemplateFile(path=path, content=content) for path, content in sorted(files.items()))
    file_digests = {file.path: digest(file.content.encode()) for file in ordered}
    input_digest = digest(canonical(inputs))
    bundle_digest = digest(canonical({"input_digest": input_digest, "assets": lock, "files": file_digests}))
    return GeneratedBundle(input_digest=input_digest, asset_lock=lock, files=ordered,
                           file_digests=file_digests, bundle_digest=bundle_digest)
