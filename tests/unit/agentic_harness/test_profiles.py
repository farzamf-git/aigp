"""Capability profile construction, closure, and validation."""

import pytest

from agentic_harness import (
    CAPABILITIES,
    CORE_PROFILE,
    FULL_PROFILE,
    HarnessApplication,
    HarnessDomain,
    build_profile,
)


def test_core_profile_contains_only_mandatory_foundation():
    assert CORE_PROFILE.capability_names == (
        "contracts",
        "config",
        "identity",
        "observability",
        "context",
        "prompts",
    )


def test_full_profile_contains_every_capability_once():
    assert FULL_PROFILE.capability_names == tuple(capability.name for capability in CAPABILITIES)
    assert len(FULL_PROFILE.capability_names) == 27
    assert len(set(FULL_PROFILE.capability_names)) == 27


def test_individual_selection_closes_dependencies():
    profile = build_profile("routing")

    assert profile.has("routing")
    assert profile.has("gateway")
    assert profile.has("registry")
    assert profile.has("policies")
    assert profile.has("cache")
    assert profile.has("finops")
    assert set(CORE_PROFILE.capability_names) <= set(profile.capability_names)


def test_group_selection_closes_dependencies():
    profile = build_profile("delivery")

    assert {"ci", "cd", "deployment", "iam"} <= set(profile.capability_names)
    assert {"evaluation", "health", "identity", "observability", "policies"} <= set(
        profile.capability_names
    )


@pytest.mark.parametrize(
    ("selection", "domain"),
    [
        ("shared", HarnessDomain.SHARED),
        ("governance", HarnessDomain.GOVERNANCE),
        ("execution", HarnessDomain.EXECUTION),
        ("control_plane", HarnessDomain.CONTROL_PLANE),
        ("delivery", HarnessDomain.DELIVERY),
    ],
)
def test_domain_selection_contains_every_domain_capability(selection, domain):
    profile = build_profile(selection)
    expected = {capability.name for capability in CAPABILITIES if capability.domain is domain}

    assert expected <= set(profile.capability_names)


def test_optional_integrations_do_not_expand_a_profile():
    profile = build_profile("cache")

    assert profile.has("cache")
    assert not profile.has("routing")
    assert not profile.has("gateway")
    assert not profile.has("memory")


def test_cache_capability_declares_governed_profile_and_optional_composition():
    capability = next(capability for capability in CAPABILITIES if capability.name == "cache")

    assert {
        "contracts",
        "config",
        "identity",
        "observability",
        "policies",
        "prompts",
    } <= set(capability.profile_requires)
    assert {
        "evaluation",
        "finops",
        "gateway",
        "guardrails",
        "health",
        "inference",
        "memory",
        "routing",
    } <= set(capability.integrates_with)


def test_rag_selection_closes_governed_dependencies_without_delivery():
    profile = build_profile("knowledge")

    assert profile.has("rag")
    assert {
        "contracts",
        "config",
        "context",
        "identity",
        "observability",
        "policies",
        "guardrails",
    } <= set(profile.capability_names)
    assert not profile.has("deployment")
    assert not profile.has("gateway")


def test_rag_capability_is_provider_neutral_and_composable():
    capability = next(capability for capability in CAPABILITIES if capability.name == "rag")

    assert capability.package_requires == ("config", "context", "contracts")
    assert {"identity", "observability", "policies", "guardrails"} <= set(
        capability.profile_requires
    )
    assert {
        "cache",
        "evaluation",
        "finops",
        "gateway",
        "health",
        "inference",
        "prompts",
        "registry",
        "routing",
    } <= set(capability.integrates_with)


def test_legacy_plane_property_maps_to_domain():
    capability = next(capability for capability in CAPABILITIES if capability.name == "routing")

    assert capability.plane is HarnessDomain.CONTROL_PLANE


def test_unknown_selection_fails_closed():
    with pytest.raises(ValueError, match="Unknown AIGP"):
        build_profile("does-not-exist")


def test_full_application_profile_is_installed():
    adoption = HarnessApplication(application="test", profile=FULL_PROFILE)
    assert adoption.unavailable_imports() == ()
    adoption.require_ready()
