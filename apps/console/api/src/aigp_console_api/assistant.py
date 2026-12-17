"""Read-only assistant proposals through a provider port; apply remains human-owned."""
from __future__ import annotations

import json
import os
from typing import Annotated, Protocol
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field, TypeAdapter

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api import control_configuration, aigp_agents, enterprise
from aigp_console_api.contracts import utc_now
from aigp_console_api.enterprise_contracts import EnterpriseControls
from aigp_console_api.inference_observation import InferenceObservation
from aigp_console_api.operations import build_projection
from aigp_console_api.operations_contracts import AssistantProposal, BuildSetupValues
from aigp_console_api.services import _digest


class AssistantResponse(ImmutableSchema):
    summary: str = Field(min_length=1, max_length=2000)
    recommendations: tuple[str, ...] = Field(max_length=8)
    proposed_configuration: dict[str, object] = Field(default_factory=dict, max_length=30)
    answer: str | None = None
    cited_docs: tuple[str, ...] = ()  # docs pack ids the runner checked
    model_ref: str | None = None  # the profile model that answered (primary or fallback)


class AssistantProvider(Protocol):
    def propose(self, *, message: str, context: dict) -> AssistantResponse: ...


class _ObservedInvoker:
    """Reports the raw provider response to the content-free observation, then returns it."""
    def __init__(self, inner, observation):
        self.inner, self.observation = inner, observation

    def invoke(self, invocation):
        response = self.inner.invoke(invocation)
        if self.observation is not None:
            self.observation.emit("provider-response", response=response.output)
        return response


class BedrockAssistantProvider:
    """Thin adapter onto the AIGP agent runner; the AWS client is confined to the Console."""
    def __init__(self, region_name=None, client=None, observation=None, state=None):
        self.region, self.observation, self.state = region_name, observation, state
        if client is None:
            import boto3

            from agentic_harness.shared.aws import sdk_config
            client = boto3.client("bedrock-runtime", region_name=region_name,
                                  config=sdk_config(connect_timeout=3, read_timeout=20, max_attempts=0))
        self.client = client

    def propose(self, *, message: str, context: dict) -> AssistantResponse:
        from agentic_harness.execution.inference.providers.bedrock_runtime import (
            BedrockConverseInvoker,
        )

        if self.observation is not None:
            self.observation.emit("dispatch")
        try:
            proposal = aigp_agents.run(
                "assistant", persona=context["section"],
                scope=aigp_agents.Scope(application_ref=context["application_ref"], environment=context.get("environment")),
                message=json.dumps({"request": message, "authorized_context": context}, ensure_ascii=False),
                tables_state=self.state, region=self.region,
                invoker=_ObservedInvoker(BedrockConverseInvoker(self.client), self.observation))
        except aigp_agents.InvalidProposal:
            if self.observation is not None:
                self.observation.emit("outcome", outcome="invalid-proposal")
            raise
        except Exception as error:
            if self.observation is not None:
                self.observation.emit("outcome", outcome="uncertain", error=error)
            raise
        return AssistantResponse(summary=proposal.summary, recommendations=proposal.recommendations,
                                 proposed_configuration=proposal.proposed_configuration, answer=proposal.answer,
                                 cited_docs=proposal.cited_docs, model_ref=proposal.model_ref)


def assistant_context(state, request, read_context=None):
    """Caller already authorized exact section/application; never include other scopes."""
    context = {"section": request.section, "application_ref": request.application_ref,
               "environment": request.environment, "control_mode": request.control_mode,
               "configuration_schema": {}, "configuration": {}}
    if read_context and read_context.get("allocation_only"):
        context["observations"] = read_context
        context["mutation_available"] = False
        context["setup_boundary"] = (
            "This exact workspace is allocated. Catalogue registration does not activate "
            "application boundaries, deployment, budget enforcement or ordinary traffic. "
            "Application source/schema/compiler and approved provider bindings are required."
        )
        return context
    if request.section == "control":
        baseline = enterprise.governance(state, request.application_ref)
        activation = state.activations.get(request.application_ref)
        profile = state.profiles.get(activation.profile_ref) if activation else None
        context.update({"inherited_controls": baseline.controls.model_dump(mode="json"),
                        "governance_digest": baseline.digest,
                        "configuration_schema": {"type": "ControlProfileManifest", "allowed_fields": list(type(baseline.controls).model_fields)},
                        "configuration": baseline.controls.model_dump(mode="json") if request.control_mode == "enterprise"
                        else profile.model_dump(mode="json") if profile else baseline.controls.model_dump(mode="json")})
        owner_projection = control_configuration.projection(state, request.application_ref)
        context["owner_configuration_contracts"] = [{
            "capability": entry.capability, "schema_name": entry.schema_name, "source_path": entry.source_path,
            "configuration_schema": entry.configuration_schema, "profile_refs": entry.profile_refs,
            "configuration": entry.configuration, "version": entry.version, "status": entry.status,
            "effect": "Reviewed input to certification; provider effects require adopter application and verification.",
        } for entry in owner_projection.entries]
        context["authentication_configuration"] = owner_projection.identity.model_dump(mode="json")
        context["gateway_spine"] = {
            "required_for_invocation_profile": True, "required_by_sdk_core": False, "inherited": True, "owner": "gateway",
            "configuration": next(entry.model_dump(mode="json") for entry in owner_projection.entries if entry.capability == "gateway"),
            "boundary": "Build references the shared gateway; it cannot replace enterprise controls. No provider resources are inferred from a binding.",
        }
        if request.control_capability:
            if request.control_mode != "enterprise":
                raise HTTPException(422, "Owner configuration assistance requires the enterprise control editor.")
            entry = next((item for item in owner_projection.entries if item.capability == request.control_capability), None)
            if entry is None:
                raise HTTPException(422, "Select a registered owner configuration capability.")
            context.update({"control_capability": entry.capability,
                "configuration_schema": {**entry.configuration_schema, "allowed_fields": [field.name for field in entry.fields]},
                "configuration": entry.configuration or {},
                "owner_configuration_version": entry.version})
    elif request.section == "build":
        systems = [system for system in state.systems.values() if system.application_ref == request.application_ref
                   and (request.environment is None or system.environment == request.environment)]
        if request.system_ref is not None:
            systems = [system for system in systems if system.system_ref == request.system_ref]
            if not systems:
                raise HTTPException(404, "Selected system is not available in the authorized application and environment.")
        if len(systems) > 1 and request.system_ref is None:
            raise HTTPException(422, "Select a system before requesting Build assistance.")
        if systems:
            selected = systems[0]
            projection = build_projection(state, selected)
            context.update({"system_ref": selected.system_ref, "choices": projection.choices.model_dump(mode="json"),
                "system_digest": selected.digest,
                "build_setup_digest": projection.setup.digest if projection.setup else None,
                "governance_digest": projection.inherited_controls.digest,
                "inherited_controls": projection.inherited_controls.controls.model_dump(mode="json"),
                "configuration_schema": {"type": "BuildSetupValues", "allowed_fields": ["use_case", "owner_ref", "runtime_ref", "sdk_ref",
                    "orchestration_ref", "identity_ref", "budget_profile_ref", "required_gate_refs", "evaluation_profile_refs"]},
                "configuration": projection.setup.model_dump(mode="json") if projection.setup else {},
                "mandatory_gate_refs": projection.mandatory_gate_refs,
                "mandatory_evaluation_profile_refs": projection.mandatory_evaluation_profile_refs})
            context["owner_configuration_inputs"] = control_configuration.certification_configuration(state, request.application_ref)
            context["composition_contract"] = {
                "type": "AgenticSystemManifest", "source": "apps/console/api/src/aigp_console_api/contracts.py",
                "agents": [agent.model_dump(mode="json") for agent in selected.agents],
                "edges": [edge.model_dump(mode="json") for edge in selected.edges],
                "entry_boundaries": selected.entry_boundaries,
                "inherited_gateway_refs": projection.inherited_gateway_refs,
                "system_schema": type(selected).model_json_schema(),
            }
    if read_context:
        context["observations"] = read_context
    return context


def safe_patch(response, context):
    """Model output is untrusted; never return authority fields or invented choices."""
    patch = response.proposed_configuration
    allowed = set(context["configuration_schema"].get("allowed_fields", ()))
    if not set(patch).issubset(allowed):
        raise ValueError("Assistant proposed fields outside the authorized editor")
    if len(json.dumps(patch, allow_nan=False).encode("utf-8")) > 12000:
        raise ValueError("Assistant configuration is too large")
    if context["section"] == "build":
        choices = context.get("choices", {})
        for field, value in patch.items():
            definition = BuildSetupValues.model_fields[field]
            annotation = Annotated[definition.annotation, *definition.metadata] if definition.metadata else definition.annotation
            TypeAdapter(annotation).validate_python(value)
        for field, collection in (("runtime_ref", "runtime_refs"), ("sdk_ref", "sdk_refs"), ("orchestration_ref", "orchestration_refs"),
                                   ("identity_ref", "identity_refs"), ("budget_profile_ref", "budget_profile_refs")):
            if field in patch and patch[field] is not None and patch[field] not in choices.get(collection, ()):
                raise ValueError("Assistant proposed an unregistered Build choice")
        for field, collection, mandatory in (("required_gate_refs", "gate_refs", "mandatory_gate_refs"),
                                              ("evaluation_profile_refs", "evaluation_profile_refs", "mandatory_evaluation_profile_refs")):
            if field in patch:
                if not isinstance(patch[field], list) or not all(isinstance(item, str) for item in patch[field]):
                    raise ValueError("Assistant required references must be arrays")
                if len(patch[field]) != len(set(patch[field])):
                    raise ValueError("Assistant required references must be unique")
                if not set(context.get(mandatory, ())).issubset(patch[field]) or not set(patch[field]).issubset(choices.get(collection, ())):
                    raise ValueError("Assistant cannot weaken inherited requirements")
        budget = context.get("inherited_controls", {}).get("finops_profile_ref")
        if budget is not None and "budget_profile_ref" in patch and patch["budget_profile_ref"] != budget:
            raise ValueError("Assistant cannot replace the inherited budget profile")
    elif context["section"] == "control":
        if context.get("control_capability"):
            control_configuration.reject_secret_values(patch)
            model = control_configuration.owner_model(context["control_capability"])
            merged = {**context.get("configuration", {}), **patch}
            model.model_validate(merged)
            return patch
        inherited = context.get("inherited_controls", {})
        EnterpriseControls.model_validate({**inherited, **patch})
        if context.get("control_mode") == "enterprise":
            return patch
        for field, value in patch.items():
            expected = inherited.get(field)
            if isinstance(expected, list):
                if not isinstance(value, list) or not set(expected).issubset(value):
                    raise ValueError("Assistant cannot weaken inherited controls")
            elif expected is not None and value != expected:
                raise ValueError("Assistant cannot replace inherited controls")
    return patch


def propose(state, request, *, can_apply, required_action, provider=None, read_context=None):
    context = assistant_context(state, request, read_context)
    proposal_ref = f"assistant-proposal:{uuid4()}"
    observation = None
    # Single owner: the assistant agent's model profile (model_profiles.toml), as for every AIGP agent.
    model = aigp_agents.load_profile(aigp_agents.load_agent("assistant").model_profile).primary
    source, limitation = "guided", None
    guided_response = AssistantResponse(summary="Review the current settings and inherited requirements before applying changes.",
        recommendations=("Select registered references in the visual editor.", "Review the generated configuration and run required checks.",
                         "Apply explicitly using your authorized role; the assistant does not apply changes."), proposed_configuration={})
    response = guided_response
    if request.section == "control":
        capability = request.control_capability
        entry = next((item for item in context.get("owner_configuration_contracts", []) if item["capability"] == capability), None)
        recommendations = (
            f"Configure {entry['schema_name']} from its AIGP owner schema." if entry else "Choose a control capability to inspect its exact AIGP configuration schema.",
            "Identity shows the configured issuer, application clients and scoped group grants; identity administration remains with the existing provider.",
            "Gateway, registry and routing are shared enterprise spines inherited by Build compositions.",
            "Review generated JSON before applying. Applying owner configuration records certification inputs and invalidates older candidate governance bindings.",
        )
        response = guided_response = guided_response.model_copy(update={"recommendations": recommendations})
    elif request.section == "build":
        response = guided_response = guided_response.model_copy(update={"recommendations": (
            "Choose registered runtime, SDK, orchestration and workload identity references.",
            "Retain inherited gateway, contracts, budget, CI gates and evaluation requirements.",
            "Map topology agents, boundaries and typed edges to AgenticSystemManifest; tools remain registered agent capability references.",
            "Apply the composition and Build setup, certify the exact bundle, then nominate for an Operator to promote.",
        )})
    elif request.section == "onboarding":
        response = guided_response = guided_response.model_copy(update={"recommendations": (
            "Allocate an application through a trusted organization policy; allocation keeps ordinary traffic quarantined.",
            "Supply source-bound schemas, configuration, service requests, and CI attestations through the application's approved adapter.",
            "Bootstrap missing owned prerequisites and publish contracts through reviewed plans before compiling verified output bindings.",
            "Certify the exact snapshot, approve its unexpired activation plan, and verify current admission and native observations.",
            "An application owner field, manifest identity claim, or catalog entry does not grant runtime authority.",
        )})
    elif request.section == "temporal":
        response = guided_response = guided_response.model_copy(update={"recommendations": (
            "Select an allocated service, namespace, and task queue before inspecting workers or exact runs.",
            "Keep native workflow state, application state, compute state, worker usability, and financial observations separate.",
            "Use an independently verified worker deployment version and retain the dependencies needed by pinned runs.",
            "History and application metadata each require their own disclosure grant; labels and search attributes are not authorization.",
            "Prepare routing changes through the approved application adapter, then review and approve the exact guarded plan.",
        )})
    try:
        if provider is None:
            region = os.getenv("AIGP_CONSOLE_ASSISTANT_REGION") or os.getenv("AWS_REGION")
            observation = InferenceObservation(proposal_ref, model, region)
            observation.emit("admitted")
            provider = BedrockAssistantProvider(region, observation=observation, state=state)
        response = provider.propose(message=request.message, context=context)
        try:
            safe_patch(response, context)
        except Exception:
            if observation is not None:
                observation.emit("outcome", outcome="invalid-proposal")
            raise
        source, model = "bedrock", response.model_ref or model
        if observation is not None:
            observation.emit("outcome", outcome="succeeded")
    except Exception as error:
        if observation is not None:
            observation.emit("outcome",
                outcome="uncertain" if observation.dispatch_started else "initialization-failed",
                error=error)
        response = guided_response
        # Fail closed and say why: the provider error is passed through as raised, never masked.
        limitation = ("Model assistance was unavailable or returned an invalid proposal "
                      f"({type(error).__name__}: {error}). Registered-contract guidance is shown; no settings changed.")
    return AssistantProposal(proposal_ref=proposal_ref, section=request.section,
        application_ref=request.application_ref, system_ref=context.get("system_ref"),
        control_mode=request.control_mode,
        control_capability=request.control_capability,
        system_digest=context.get("system_digest"), build_setup_digest=context.get("build_setup_digest"),
        governance_digest=context.get("governance_digest"), source=source, model_ref=model if source == "bedrock" else None,
        summary=response.summary, recommendations=response.recommendations,
        proposed_configuration=response.proposed_configuration if source == "bedrock" else {}, can_apply=can_apply,
        answer=response.answer if source == "bedrock" else None,
        cited_docs=response.cited_docs if source == "bedrock" else (),
        required_action=required_action, context_digest=_digest(context), observed_at=utc_now(), limitation=limitation)
