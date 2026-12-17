"""Application-owned Console projections loaded through a narrow extension seam."""

from __future__ import annotations

import importlib
import os
from collections.abc import Callable, Mapping
from typing import Any

from agentic_harness.core import ControlProfileManifest
from aigp_console_api.contracts import (
    AgenticSystemManifest,
    ConsoleDeploymentTarget,
    ControlActivation,
    HealthProjection,
    ReviewProjection,
    ScopeRef,
)
from aigp_console_api.enterprise_contracts import RuntimeObservation
from aigp_console_api.operations_contracts import AssetOwnership, BuildChoices, ResourceInstance
from aigp_console_api.state import ConsoleState

AdoptionFactory = Callable[[], Mapping[str, Any]]


def load_adoption_factory(reference: str) -> AdoptionFactory:
    """Load ``module:function`` without making the Console depend on an adopter."""

    module_name, separator, attribute = reference.partition(":")
    if not separator or not module_name or not attribute:
        raise RuntimeError("AIGP_CONSOLE_ADOPTION_FACTORY must use module:function")
    module = importlib.import_module(module_name)
    factory = getattr(module, attribute, None)
    if not callable(factory):
        raise RuntimeError(f"Console adoption factory is not callable: {reference}")
    return factory


def apply_adoption_bundle(
    state: ConsoleState, bundle: Mapping[str, Any], *, seed_persisted: bool = True,
) -> None:
    """Load configured projections and optionally seed absent persisted records."""

    scopes = tuple(ScopeRef.model_validate(item) for item in bundle.get("scopes", ()))
    profiles = tuple(
        ControlProfileManifest.model_validate(item)
        for item in bundle.get("control_profiles", ())
    )
    systems = tuple(
        AgenticSystemManifest.model_validate(item) for item in bundle.get("systems", ())
    )
    activations = tuple(
        ControlActivation.model_validate(item) for item in bundle.get("control_activations", ())
    )
    health = tuple(HealthProjection.model_validate(item) for item in bundle.get("health", ()))
    reviews = tuple(ReviewProjection.model_validate(item) for item in bundle.get("reviews", ()))
    targets = tuple(ConsoleDeploymentTarget.model_validate(item) for item in bundle.get("targets", ()))
    runtime_observations = tuple(RuntimeObservation.model_validate(item)
                                 for item in bundle.get("runtime_observations", ()))
    configured_resources = tuple(ResourceInstance.model_validate(item) for item in bundle.get("resources", ()))
    application_ownership = {key: AssetOwnership.model_validate(value)
                             for key, value in bundle.get("application_ownership", {}).items()}
    configured_build_choices = {key: BuildChoices.model_validate(value)
                                for key, value in bundle.get("build_choices", {}).items()}
    activation_scopes = bundle.get("activation_scopes", {})
    if not isinstance(activation_scopes, Mapping):
        raise ValueError("activation_scopes must be a mapping")
    source_revisions = bundle.get("source_revisions", {})
    if not isinstance(source_revisions, Mapping) or any(
        not isinstance(key, str) or not key.strip() or len(key) > 128
        or not isinstance(value, str) or not value.strip() or len(value) > 512
        for key, value in source_revisions.items()
    ):
        raise ValueError("source_revisions must map provider references to resolved revisions")
    from aigp_console_api.work import put_once

    with state.lock:
        state.source_revisions.update(source_revisions)
        state.application_ownership.update(application_ownership)
        state.configured_resources.update({item.resource_ref: item for item in configured_resources})
        state.configured_build_choices.update(configured_build_choices)
        # Configured observations are an adopter-supplied read projection.
        # API seeding must not acquire write access to the worker-owned partition.
        state.configured_runtime_observations.update({
            observation.observation_ref: observation for observation in runtime_observations
        })
        # Workers need the same current registries as the API, but may not seed
        # API-owned partitions or replace their own persisted observation history.
        if not seed_persisted:
            return
        for item in scopes:
            put_once(state.scopes, item.safe_ref, item)
        for item in systems:
            put_once(state.systems, item.system_ref, item)
        for item in profiles:
            put_once(state.profiles, item.ref, item)
        for item in activations:
            scope_ref = activation_scopes.get(item.profile_ref)
            if not isinstance(scope_ref, str) or not scope_ref:
                raise ValueError(f"activation scope missing for {item.profile_ref}")
            put_once(state.activations, scope_ref, item)
        for item in health:
            put_once(state.health, item.component_ref, item)
        for item in reviews:
            put_once(state.reviews, item.review_ref, item)
        for item in targets:
            put_once(state.targets, item.target_ref, item)


def apply_configured_adoption(state: ConsoleState, *, seed_persisted: bool = True) -> None:
    reference = os.getenv("AIGP_CONSOLE_ADOPTION_FACTORY")
    if reference:
        apply_adoption_bundle(
            state, load_adoption_factory(reference)(), seed_persisted=seed_persisted,
        )


__all__ = [
    "AdoptionFactory",
    "apply_adoption_bundle",
    "apply_configured_adoption",
    "load_adoption_factory",
]
