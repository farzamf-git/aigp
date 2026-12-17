"""Scoped curated asset lifecycle and safe, application-owned generation.

Registry owns asset metadata; the existing scoped repository provides storage.
Approval delegates verification to an operator-configured evidence port.
Rendering is local and bounded. Certification and deployment stay with Build
and Execute; a generated bundle confers no authority.
"""
from __future__ import annotations

import importlib
import os
from datetime import UTC, datetime
from typing import Protocol
from uuid import uuid4

from fastapi import HTTPException

from agentic_harness.control_plane.registry.marketplace import AdapterFeatures
from agentic_harness_delivery.development import (
    GenerationSpec,
    InheritedControls,
    LockedAsset,
    generate,
)
from agentic_harness_delivery.development.generator import canonical, digest
from aigp_console_api.marketplace_contracts import (
    AssetVerification,
    CataloguePage,
    CatalogueVersion,
    DeveloperOptions,
    GenerationSelection,
    ProjectGeneration,
    PublishAsset,
    UpgradePreview,
)
from aigp_console_api.onboarding.service import actor, header
from aigp_console_api.onboarding_contracts import ArtifactRef, content_digest
from aigp_console_api.onboarding_repository import Write

REQUIRED_CHECKS = {"signature", "provenance", "dependencies", "vulnerabilities", "license", "tests"}
REQUIRED_BINDINGS = ("identity", "gateway", "registry", "policy", "contracts", "configuration", "observability", "finops")
PROTECTED_FILES = {"requirements.txt", "aigp-project.json", "aigp-dependencies.lock.json", "contracts.json", "ci.json", "onboarding-inputs.json", "deployment-inputs.json"}


def fail(message, status=422):
    raise HTTPException(status, {"code": "marketplace_invalid", "message": message,
                                "owning_capability": "registry", "retriable": False})


def asset_key(asset_ref, version):
    return "asset-version:" + content_digest([asset_ref, version]).removeprefix("sha256:")


def selection_key(system_ref):
    return "generation-selection:" + content_digest(system_ref).removeprefix("sha256:")


class AssetVerifier(Protocol):
    """Trusted port; never constructed from a browser/plugin/manifest field."""
    def verify(self, *, scope_ref, manifest, template, manifest_digest, reviewer_ref) -> AssetVerification: ...


def adapters():
    # Exact pins are optional project dependencies, not Runtime dependencies.
    common = dict(
        supported_features=("sync_call", "input_validation", "output_validation", "governed_boundary"),
        unsupported_features=("streaming", "checkpointing", "cancellation", "durable_replay", "direct_model", "direct_tool"),
        conformance_profile_ref="conformance:aigp-governed-call@1",
    )
    return (
        AdapterFeatures(adapter_ref="adapter:aigp-callable@1", framework="sdk_callable",
                        documentation_ref="documentation:aigp-public-runtime", **common),
        AdapterFeatures(adapter_ref="adapter:strands-tools@1", framework="strands_tools",
                        framework_version="1.62.0", required_packages=("strands-agents==1.62.0",),
                        documentation_ref="https://strandsagents.com/docs/user-guide/concepts/tools/python-tools/", **common),
        AdapterFeatures(adapter_ref="adapter:langgraph-node@1", framework="langgraph_node",
                        framework_version="1.2.16", required_packages=("langgraph==1.2.16",),
                        documentation_ref="https://docs.langchain.com/oss/python/langgraph/graph-api", **common),
    )


class MarketplaceService:
    def __init__(self, onboarding, state, *, verifier=None):
        self.onboarding, self.repository, self.state = onboarding, onboarding.repository, state
        self.verifier = verifier

    def scope(self, application, environment, principal, action="marketplace:read"):
        return self.onboarding.resolve_scope(application, environment, principal, action=action)

    def record(self, scope, kind, ref, model):
        row = self.repository.get(scope.scope_ref, kind, ref, model)
        if row is None:
            fail("This record is unavailable in the selected application environment.", 404)
        return row

    def _apply(self, scope, action, principal, key, envelope, writes):
        return self.onboarding._commit(scope.scope_ref, action, principal, key, envelope, writes,
            writes[0].kind, writes[0].value, result_ref=writes[0].ref)

    def replay(self, scope, action, principal, key, envelope, model):
        existing, _, _ = self.onboarding._existing(scope.scope_ref, action, principal, key, envelope)
        if existing:
            return self.onboarding.replay_result(existing, model)
        return None

    def options(self, scope, principal):
        systems = tuple({"system_ref": item.system_ref, "label": item.system_ref}
                        for item in self.state.systems.values()
                        if item.application_ref == scope.application_ref
                        and "environment:" + item.environment.removeprefix("environment:") == scope.environment)
        drafts = ()
        if systems:
            from agentic_harness_delivery.development.templates import generic_templates
            setup = self.state.build_setups.get(systems[0]["system_ref"])
            if setup and setup.required_gate_refs:
                drafts = tuple(PublishAsset(manifest=manifest, template=template)
                    for manifest, template in generic_templates(publisher_ref=actor(principal), owner_ref=setup.owner_ref,
                        sdk_release=setup.sdk_ref.rsplit("@", 1)[-1], runtime_ref=setup.runtime_ref,
                        orchestration_ref=setup.orchestration_ref, gate_ref=setup.required_gate_refs[0]))
        return DeveloperOptions(adapters=adapters(), systems=systems, required_bindings=REQUIRED_BINDINGS,
                                verifier_configured=self.verifier is not None, publishing_actor_ref=actor(principal),
                                template_drafts=drafts)

    def list_assets(self, scope, *, limit=30, cursor=None, state=None, kind=None, owner=None):
        # Exact scope query and authenticated cursor before filters/counts.
        filter_key = f"marketplace:{state or ''}:{kind or ''}:{owner or ''}"
        filter_digest = content_digest(filter_key)
        after = self.onboarding.cursors.decode(cursor, scope=scope.scope_ref, kind="marketplace-asset", filter_digest=filter_digest) if cursor else None
        rows, next_key = self.repository.page(scope.scope_ref, "marketplace-asset", CatalogueVersion, limit=limit, after=after)
        selected = tuple(row for row in rows if (state is None or row.state == state)
                         and (kind is None or row.manifest.kind == kind)
                         and (owner is None or row.manifest.owner_ref == owner))
        next_cursor = self.onboarding.cursors.encode(scope=scope.scope_ref, kind="marketplace-asset", filter_digest=filter_digest, after=next_key) if next_key else None
        return CataloguePage(items=selected, next_cursor=next_cursor, has_more=bool(next_key),
                             coverage="page" if cursor or next_key else "complete")

    def publish(self, scope, principal, key, envelope):
        if result := self.replay(scope, "marketplace:publish", principal, key, envelope, CatalogueVersion):
            return result
        if envelope.expected_revision != 0 or envelope.subject_ref is not None:
            fail("Publishing creates an immutable version; expected revision must be zero.")
        payload, by = envelope.payload, actor(principal)
        if payload.manifest.publisher_ref != by:
            fail("The publisher must be the current authenticated principal.", 403)
        policy = next((item for item in self.onboarding.policies
                       if item.policy_ref == scope.environment_policy_ref
                       and item.environment == scope.environment
                       and item.security_domain_ref == scope.security_domain_ref), None)
        if policy is None or payload.manifest.owner_ref not in policy.permitted_owner_refs:
            fail("Select an owner permitted by this application's approved allocation policy.", 403)
        raw = canonical(payload.template.model_dump(mode="json"))
        if digest(raw) != payload.manifest.artifact.digest or len(raw) != payload.manifest.artifact.size_bytes:
            fail("Template bytes differ from the manifest's exact digest/size.")
        ref = asset_key(payload.manifest.asset_ref, payload.manifest.version)
        artifact = ArtifactRef(artifact_ref=payload.manifest.artifact.artifact_ref,
                               digest=digest(raw), size_bytes=len(raw),
                               media_type=payload.manifest.artifact.media_type,
                               publisher_ref=by, signature_ref=payload.manifest.provenance.signature_ref,
                               schema_ref="schema:aigp.development.template.v1")
        self.repository.put_artifact(scope.scope_ref, artifact, raw)
        record = CatalogueVersion(**header(ref, scope.scope_ref, by), manifest=payload.manifest,
                                  manifest_digest=content_digest(payload.manifest.model_dump(mode="json")), artifact=artifact)
        self._apply(scope, "marketplace:publish", principal, key, envelope,
                    (Write(scope.scope_ref, "marketplace-asset", ref, record),))
        return record

    def transition(self, scope, principal, key, envelope, ref):
        requested = envelope.payload.state
        action = "marketplace:publish" if requested == "submitted" else "marketplace:review"
        principal.require(action, scope.scope_ref)
        if result := self.replay(scope, action, principal, key, envelope, CatalogueVersion):
            return result
        current = self.record(scope, "marketplace-asset", ref, CatalogueVersion)
        if current.revision != envelope.expected_revision:
            fail("Asset changed. Reload its current revision.", 409)
        transitions = {"draft": {"submitted"}, "submitted": {"quarantined", "approved", "revoked"},
                       "quarantined": {"submitted", "revoked"}, "approved": {"approved", "deprecated", "revoked"},
                       "deprecated": {"approved", "revoked"}, "revoked": set()}
        if requested not in transitions[current.state]:
            fail("The requested lifecycle transition is not available.", 409)
        by = actor(principal)
        if requested == "submitted" and current.manifest.publisher_ref != by:
            fail("Only the version's publisher may submit it.", 403)
        if action == "marketplace:review" and current.manifest.publisher_ref == by:
            fail("A publisher cannot review its own asset version.", 403)
        verification = current.verification
        if requested == "approved":
            if self.verifier is None:
                fail("A trusted signature, provenance, dependency, vulnerability, license and test verifier is required.", 503)
            template = self._template(scope, current)
            verification = self.verifier.verify(scope_ref=scope.scope_ref, manifest=current.manifest,
                                                template=template, manifest_digest=current.manifest_digest, reviewer_ref=by)
            verification = AssetVerification.model_validate(verification.model_dump(mode="json"))
            self._valid_verification(scope, current, verification)
            self._closure(scope, current, root_unapproved=True)
        updated = current.model_copy(update={"revision": current.revision + 1, "state": requested,
                     "updated_at": datetime.now(UTC), "updated_by_ref": by, "reviewed_by_ref": by if action == "marketplace:review" else None,
                     "verification": verification, "reason": envelope.payload.reason})
        self._apply(scope, action, principal, key, envelope, (Write(scope.scope_ref, "marketplace-asset", ref, updated, current.revision),))
        return updated

    def _valid_verification(self, scope, record, verification):
        now = datetime.now(UTC)
        if (verification.scope_ref != scope.scope_ref
                or verification.manifest_digest != record.manifest_digest
                or verification.artifact_digest != record.artifact.digest
                or verification.signature_ref != record.manifest.provenance.signature_ref
                or verification.attestation_ref != record.manifest.provenance.attestation_ref
                or set(verification.checks) != REQUIRED_CHECKS
                or verification.expires_at <= now or verification.created_at > now):
            fail("Approval evidence is stale, incomplete, or belongs to different immutable inputs.", 409)

    def _template(self, scope, record):
        from agentic_harness_delivery.development import TemplateDocument
        from aigp_console_api.onboarding.canonical import parse_finite_json
        return TemplateDocument.model_validate(parse_finite_json(self.repository.get_artifact(scope.scope_ref, record.artifact), maximum_bytes=1_048_576))

    def _closure(self, scope, root, *, root_unapproved=False):
        found, visiting = {}, set()
        def visit(record, is_root=False):
            if record.ref in visiting:
                fail("The selected dependency closure contains a cycle.")
            if record.ref in found:
                return
            if not (is_root and root_unapproved):
                if record.state not in {"approved", "deprecated"} or record.verification is None:
                    fail("Every required asset must have current approval; revoked/unreviewed versions cannot be adopted.", 409)
                self._valid_verification(scope, record, record.verification)
            visiting.add(record.ref)
            for dependency in record.manifest.dependencies:
                # Optional integrations are declarations, not implicit installs.
                # A project uses a separate explicitly selected approved component.
                if dependency.optional:
                    continue
                child = self.repository.get(scope.scope_ref, "marketplace-asset", asset_key(dependency.asset_ref, dependency.version), CatalogueVersion)
                if child is None or child.manifest_digest != dependency.manifest_digest:
                    fail("A required dependency is missing or differs from its exact approved digest.")
                visit(child)
            visiting.remove(record.ref)
            found[record.ref] = record
            if len(found) > 32:
                fail("The dependency closure exceeds 32 versions.")
        visit(root, True)
        # Root first for its parameter declarations; remaining order deterministic.
        return (root, *sorted((row for ref, row in found.items() if ref != root.ref), key=lambda row: row.ref))

    def _spec(self, scope, request):
        from aigp_console_api.control_configuration import configuration_digest
        from aigp_console_api.enterprise import assert_profile_governance, governance
        from aigp_console_api.operations import ci_setup_detail
        system = self.state.systems.get(request.system_ref)
        if (system is None or system.application_ref != scope.application_ref
                or "environment:" + system.environment.removeprefix("environment:") != scope.environment):
            fail("Select an existing system in this exact application environment.", 404)
        setup = self.state.build_setups.get(system.system_ref)
        if setup is None:
            fail("Apply the governed Build setup before generating a project.")
        ci_setup_detail(self.state, system)
        baseline = governance(self.state, scope.application_ref)
        profile = self.state.profiles.get(system.control_profile_ref)
        if profile is None:
            fail("The current inherited Control profile is unavailable.", 409)
        assert_profile_governance(self.state, profile, application_ref=scope.application_ref)
        gateway_refs = self._shared_bindings(scope, "gateway", system.environment)
        registry_refs = self._shared_bindings(scope, "registry", system.environment)
        if len(gateway_refs) != 1 or len(registry_refs) != 1:
            fail("Register exactly one inherited Gateway and Registry binding for this application environment.")
        sdk_release = setup.sdk_ref.rsplit("@", 1)[-1]
        selected_adapter = next((item for item in adapters() if item.adapter_ref == request.adapter_ref), None)
        if selected_adapter is None:
            fail("Select a registered optional adapter.")
        required = {"identity": profile.identity_profile_ref, "gateway": gateway_refs[0],
                    "registry": registry_refs[0], "policy": next(iter(profile.policy_profile_refs), None),
                    "contracts": next(iter(profile.contract_profile_refs), None), "configuration": profile.ref,
                    "observability": profile.observability_profile_ref, "finops": profile.finops_profile_ref}
        if any(value is None for value in required.values()):
            fail("Identity, policy, contracts, shared services, FinOps and observability bindings are mandatory.")
        spec = GenerationSpec(project_name=request.project_name, application_ref=scope.application_ref,
            environment_ref=scope.environment, system_ref=system.system_ref, scope_ref=scope.scope_ref,
            sdk_release=sdk_release, runtime_ref=setup.runtime_ref, orchestration_ref=setup.orchestration_ref,
            adapter=selected_adapter, inherited=InheritedControls(control_profile_ref=profile.ref,
            control_profile_digest=profile.digest, governance_digest=baseline.digest,
            owner_configuration_digest=configuration_digest(self.state, scope.application_ref),
            identity_ref=required["identity"], gateway_ref=required["gateway"], registry_ref=required["registry"],
            policy_refs=profile.policy_profile_refs, contract_refs=profile.contract_profile_refs, configuration_ref=profile.ref,
            observability_ref=required["observability"], finops_ref=required["finops"], required_gate_refs=setup.required_gate_refs),
            evaluation_refs=setup.evaluation_profile_refs, parameters=request.parameters, binding_refs=required,
            input_contract_ref=system.agents[0].input_contract_ref, output_contract_ref=system.agents[0].output_contract_ref,
            budget_profile_ref=setup.budget_profile_ref)
        return system, spec

    def _shared_bindings(self, scope, owner, environment):
        """Reuse the approved platform service; never provision a template copy.

        Registration is configured intent. Provider acceptance is still checked
        by the existing certification/onboarding owners.
        """
        composition = getattr(self.onboarding, "platform_registration", None)
        if composition is not None:
            from aigp_console_api.onboarding.platform import (
                ENTRY_KIND,
                RegisteredService,
                profile_for,
            )
            approved = profile_for(composition.configuration, scope)
            expected = {item.service_ref: item for item in approved.services if item.owner == owner}
            rows, next_key = self.repository.page(scope.scope_ref, ENTRY_KIND, RegisteredService, limit=100)
            if next_key:
                fail("Registered service closure exceeds the bounded catalogue profile.", 409)
            result = []
            for row in rows:
                if row.service.owner != owner:
                    continue
                declared = expected.get(row.service.service_ref)
                if (declared is None or row.service != declared
                        or row.application_ref != scope.application_ref or row.environment != scope.environment):
                    fail("Shared service registration differs from the current approved application profile.", 409)
                if declared.provider_binding_ref is not None:
                    result.append(declared.provider_binding_ref)
            return tuple(dict.fromkeys(result))
        return tuple(item.resource_ref for item in self.state.configured_resources.values()
                     if item.application_ref == scope.application_ref and item.capability == owner
                     and item.environment in {None, environment})

    def generate_project(self, scope, principal, key, envelope):
        if result := self.replay(scope, "marketplace:generate", principal, key, envelope, ProjectGeneration):
            return result
        if envelope.expected_revision != 0 or envelope.subject_ref is not None:
            fail("Generation creates a new immutable bundle; expected revision must be zero.")
        root = self.record(scope, "marketplace-asset", envelope.payload.asset_version_ref, CatalogueVersion)
        records = self._closure(scope, root)
        system, spec = self._spec(scope, envelope.payload)
        if previous := envelope.payload.previous_generation_ref:
            old = self.record(scope, "marketplace-generation", previous, ProjectGeneration)
            if old.system_ref != system.system_ref:
                fail("Upgrade/rollback lineage must remain in the same system.")
        try:
            bundle = generate(spec, tuple(LockedAsset(manifest=row.manifest, manifest_digest=row.manifest_digest,
                                                     artifact=self._template(scope, row)) for row in records))
        except ValueError as error:
            fail(str(error))
        ref = f"generation:{uuid4()}"
        raw = canonical(bundle.model_dump(mode="json"))
        artifact = ArtifactRef(artifact_ref="artifact:aigp-project:" + digest(raw).removeprefix("sha256:"), digest=digest(raw), size_bytes=len(raw),
                               media_type="application/vnd.aigp.project.v1+json", schema_ref="schema:aigp.development.bundle.v1",
                               publisher_ref=actor(principal))
        self.repository.put_artifact(scope.scope_ref, artifact, raw)
        row = ProjectGeneration(**header(ref, scope.scope_ref, actor(principal)), system_ref=system.system_ref,
                                system_digest=system.digest, spec=spec, bundle=bundle, artifact=artifact,
                                previous_generation_ref=envelope.payload.previous_generation_ref)
        self._apply(scope, "marketplace:generate", principal, key, envelope,
                    (Write(scope.scope_ref, "marketplace-generation", ref, row),))
        return row

    def edit_project(self, scope, principal, key, envelope, ref):
        if result := self.replay(scope, "marketplace:generate", principal, key, envelope, ProjectGeneration):
            return result
        row = self.record(scope, "marketplace-generation", ref, ProjectGeneration)
        self._assert_no_active_ci(row)
        if row.revision != envelope.expected_revision:
            fail("Generated project changed. Reload the current revision.", 409)
        original = {item.path: item.content for item in row.bundle.files}
        files = {item.path: item.content for item in envelope.payload.files}
        if len(files) != len(envelope.payload.files) or set(files) != set(original):
            fail("Edits must preserve the reviewed file inventory.")
        if any(files.get(path) != original[path] for path in PROTECTED_FILES):
            fail("Inherited controls, locks, contracts and gates must be regenerated through their owners; editable source cannot weaken them.")
        if sum(len(value.encode()) for value in files.values()) > 2_097_152:
            fail("Edited project exceeds the bounded file budget.")
        digests = {path: digest(content.encode()) for path, content in sorted(files.items())}
        updated = row.model_copy(update={"revision": row.revision + 1, "updated_by_ref": actor(principal),
            "updated_at": datetime.now(UTC), "edited_files": envelope.payload.files,
            "edited_file_digests": digests, "edited_digest": digest(canonical(digests)),
            "source_revision": None, "source_digest": None})
        self._apply(scope, "marketplace:generate", principal, key, envelope,
                    (Write(scope.scope_ref, "marketplace-generation", ref, updated, row.revision),))
        return updated

    def bind_project(self, scope, principal, key, envelope, ref):
        principal.require("build:submit-ci", scope.scope_ref)
        if result := self.replay(scope, "marketplace:generate", principal, key, envelope, ProjectGeneration):
            self._mark_system(scope, result)
            return result
        row = self.record(scope, "marketplace-generation", ref, ProjectGeneration)
        self._assert_no_active_ci(row)
        if row.revision != envelope.expected_revision:
            fail("Project changed before source binding.", 409)
        self.eligible(scope, row)
        selection_ref = selection_key(row.system_ref)
        current = self.repository.get(scope.scope_ref, "marketplace-selection", selection_ref, GenerationSelection)
        by = actor(principal)
        updated = row.model_copy(update={"revision": row.revision + 1, "updated_by_ref": by,
            "updated_at": datetime.now(UTC), "source_revision": envelope.payload.source_revision,
            "source_digest": envelope.payload.source_digest})
        selection = GenerationSelection(**header(selection_ref, scope.scope_ref, by),
                                        system_ref=row.system_ref, generation_ref=row.ref)
        if current:
            selection = selection.model_copy(update={"revision": current.revision + 1,
                "created_at": current.created_at, "created_by_ref": current.created_by_ref})
        # Fence the legacy Build path before the owner-local transaction. If
        # either storage plane is unavailable, CI fails closed; a retry can
        # reconcile the same source-binding command.
        self._mark_system(scope, row)
        self._apply(scope, "marketplace:generate", principal, key, envelope, (
            Write(scope.scope_ref, "marketplace-generation", ref, updated, row.revision),
            Write(scope.scope_ref, "marketplace-selection", selection_ref, selection, current.revision if current else None),
        ))
        return updated

    def _mark_system(self, scope, row):
        # Scope locator only; durable values remain in the owner-local repository.
        # No authority or asset data is embedded in this Console lookup marker.
        from aigp_console_api.contracts import WorkerDocument
        from aigp_console_api.work import commit_records
        index_ref = "marketplace-system:" + content_digest(row.system_ref).removeprefix("sha256:")
        existing = self.state.worker_documents.get(index_ref)
        marker = WorkerDocument(document_ref=index_ref, attributes={"scope_ref": scope.scope_ref,
            "application_ref": scope.application_ref, "environment": scope.environment, "system_ref": row.system_ref})
        if existing and existing.attributes != marker.attributes:
            fail("This system is already bound to another application environment.", 409)
        if existing is None:
            commit_records(self.state, (("worker_documents", index_ref, marker, None),))

    def _assert_no_active_ci(self, row):
        if any(job.kind == "ci" and job.scope_ref in {row.system_ref, row.spec.application_ref}
               and job.state in {"queued", "running"} for job in self.state.jobs.values()):
            fail("Wait for active certification to finish before changing project source.", 409)

    def eligible(self, scope, row):
        from aigp_console_api.control_configuration import configuration_digest
        from aigp_console_api.enterprise import governance
        system = self.state.systems.get(row.system_ref)
        if system is None or system.digest != row.system_digest:
            fail("The generated composition changed. Regenerate and recertify.", 409)
        setup = self.state.build_setups.get(row.system_ref)
        if (setup is None or setup.runtime_ref != row.spec.runtime_ref
                or setup.orchestration_ref != row.spec.orchestration_ref
                or setup.sdk_ref.rsplit("@", 1)[-1] != row.spec.sdk_release
                or setup.required_gate_refs != row.spec.inherited.required_gate_refs
                or setup.evaluation_profile_refs != row.spec.evaluation_refs
                or setup.budget_profile_ref != row.spec.budget_profile_ref):
            fail("Reviewed Build choices changed. Regenerate and recertify.", 409)
        if (governance(self.state, scope.application_ref).digest != row.spec.inherited.governance_digest
                or configuration_digest(self.state, scope.application_ref) != row.spec.inherited.owner_configuration_digest):
            fail("Inherited controls changed. Regenerate and recertify.", 409)
        if (self._shared_bindings(scope, "gateway", system.environment) != (row.spec.inherited.gateway_ref,)
                or self._shared_bindings(scope, "registry", system.environment) != (row.spec.inherited.registry_ref,)):
            fail("Inherited shared Gateway/Registry bindings changed. Regenerate and recertify.", 409)
        for item in row.bundle.asset_lock:
            asset = self.record(scope, "marketplace-asset", asset_key(item["asset_ref"], item["version"]), CatalogueVersion)
            if asset.manifest_digest != item["manifest_digest"]:
                fail("The immutable dependency lock is unavailable.", 409)
            self._closure(scope, asset)

    def upgrade(self, scope, generation_ref, asset_ref):
        row = self.record(scope, "marketplace-generation", generation_ref, ProjectGeneration)
        new = self.record(scope, "marketplace-asset", asset_ref, CatalogueVersion)
        # The root is identified by the generator inputs, not sorted lock order.
        old = next((self.record(scope, "marketplace-asset", asset_key(item["asset_ref"], item["version"]), CatalogueVersion)
                    for item in row.bundle.asset_lock if item["asset_ref"] == new.manifest.asset_ref), None)
        if old is None:
            fail("Select another version of an asset used by this project.")
        self._closure(scope, new)
        changed = tuple(key for key in ("compatibility", "dependencies", "artifact", "parameters", "required_binding_kinds")
                        if getattr(old.manifest, key) != getattr(new.manifest, key))
        return UpgradePreview(from_generation_ref=row.ref, to_asset_version_ref=new.ref, changed_fields=changed,
            permission_additions=tuple(sorted(set(new.manifest.permission_refs) - set(old.manifest.permission_refs))),
            gate_additions=tuple(sorted(set(new.manifest.required_gate_refs) - set(old.manifest.required_gate_refs))),
            egress_additions=tuple(sorted(set(new.manifest.egress_refs) - set(old.manifest.egress_refs))))


def service_from_environment(onboarding, state):
    verifier = None
    if configured := os.getenv("AIGP_CONSOLE_MARKETPLACE_VERIFIER_FACTORY"):
        module, separator, name = configured.partition(":")
        if not separator or not module or not name:
            raise RuntimeError("Marketplace verifier requires a trusted module:function factory")
        verifier = getattr(importlib.import_module(module), name)()
    return MarketplaceService(onboarding, state, verifier=verifier)


def _selection(state, system):
    service = getattr(state, "marketplace_service", None)
    marker_ref = "marketplace-system:" + content_digest(system.system_ref).removeprefix("sha256:")
    marker = state.worker_documents.get(marker_ref)
    if marker is None:
        return None
    if service is None:
        fail("Marketplace eligibility service is required for this generated system.", 503)
    from aigp_console_api.onboarding.service import INDEX_SCOPE, binding_key
    from aigp_console_api.onboarding_contracts import EnvironmentBinding, ScopeBindingIndex
    index = service.repository.get(INDEX_SCOPE, "binding-index",
        binding_key(marker.attributes["application_ref"], marker.attributes["environment"]), ScopeBindingIndex)
    if index is None or index.binding_scope_ref != marker.attributes["scope_ref"]:
        fail("Generated application binding index is unavailable or changed.", 409)
    scope = service.repository.get(index.binding_scope_ref, "binding", index.environment_binding_ref, EnvironmentBinding)
    if scope is None or scope.application_ref != system.application_ref or scope.environment != marker.attributes["environment"]:
        fail("Generated application environment is unavailable or changed.", 409)
    selected = service.record(scope, "marketplace-selection", selection_key(system.system_ref), GenerationSelection)
    return service, scope, service.record(scope, "marketplace-generation", selected.generation_ref, ProjectGeneration)


def lineage_snapshot(row):
    return {"schema_version": "aigp.development.lineage.v1", "generation_ref": row.ref,
            "generation_revision": row.revision, "scope_ref": row.scope_ref, "system_ref": row.system_ref,
            "system_digest": row.system_digest, "input_digest": row.bundle.input_digest,
            "bundle_digest": row.bundle.bundle_digest, "asset_lock": list(row.bundle.asset_lock),
            "generated_file_digests": row.bundle.file_digests, "edited_file_digests": row.edited_file_digests,
            "edited_digest": row.edited_digest, "source_revision": row.source_revision, "source_digest": row.source_digest,
            "control_profile_digest": row.spec.inherited.control_profile_digest,
            "governance_digest": row.spec.inherited.governance_digest,
            "previous_generation_ref": row.previous_generation_ref}


def ci_detail(state, system, source_revision):
    selected = _selection(state, system)
    if selected is None:
        return {}
    service, scope, row = selected
    service.eligible(scope, row)
    if row.source_revision != source_revision or row.source_digest is None:
        fail("Bind the current edited project to this exact source revision before submitting CI.", 409)
    snapshot = lineage_snapshot(row)
    return {"marketplace_lineage_snapshot": snapshot, "marketplace_lineage_digest": content_digest(snapshot)}


def certify_lineage(state, job, detail, candidate):
    expected = detail.get("marketplace_lineage_snapshot", {})
    returned = getattr(candidate, "marketplace_lineage_snapshot", {})
    if expected != returned:
        raise ValueError("Worker candidate differs from the exact template/project/source lineage")
    if not expected:
        return candidate
    system = state.systems.get(candidate.system_ref)
    if system is None:
        raise ValueError("Generated composition is unavailable")
    current = ci_detail(state, system, candidate.source_revision)
    if current != {key: detail[key] for key in current}:
        raise ValueError("Generated project changed before certification")
    proven = any((item := state.evidence.get(ref)) is not None
                 and item.outcome == "passed" and item.journey_ref == job.journey_ref
                 and item.attributes.get("marketplace_lineage_digest") == detail["marketplace_lineage_digest"]
                 and item.attributes.get("source_digest") == expected["source_digest"]
                 for ref in candidate.evidence_refs)
    if not proven:
        raise ValueError("CI must verify the actual source artifact and complete generated/edited file lock")
    return candidate


def assert_candidate_eligible(state, candidate, system):
    snapshot = getattr(candidate, "marketplace_lineage_snapshot", {})
    selected = _selection(state, system)
    if not snapshot:
        if selected is not None:
            fail("This generated system requires certified template/project lineage.", 409)
        return
    if selected is None:
        fail("Certified marketplace lineage is unavailable.", 409)
    service, scope, _current = selected
    # Historical candidate lineage never follows the latest project selection.
    row = service.record(scope, "marketplace-generation", snapshot["generation_ref"], ProjectGeneration)
    service.eligible(scope, row)
    if lineage_snapshot(row) != snapshot:
        fail("Generated source changed after certification. Recertify.", 409)
