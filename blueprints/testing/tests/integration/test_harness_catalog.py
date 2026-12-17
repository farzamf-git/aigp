"""End-to-end local certification catalog and planning checks."""

from pathlib import Path

from agentic_harness import CAPABILITIES, FULL_PROFILE
from agentic_harness_testing import PlanRequest
from agentic_harness_testing.contracts import SideEffectClass
from agentic_harness_testing.integrations import build_harness_planner, load_harness_catalog

ROOT = Path(__file__).resolve().parents[4]


def test_canonical_catalog_covers_full_profile_exactly_once() -> None:
    catalog = load_harness_catalog(ROOT)
    capability_names = tuple(manifest.capability for manifest in catalog.manifests)

    assert set(capability_names) == set(FULL_PROFILE.capability_names)
    assert set(capability_names) == {capability.name for capability in CAPABILITIES}
    assert len(capability_names) == len(set(capability_names)) == len(CAPABILITIES)


def test_full_local_plan_covers_every_capability_and_required_edge() -> None:
    catalog = load_harness_catalog(ROOT)
    plan = build_harness_planner(ROOT).plan(
        PlanRequest(request_id="full-profile-local", profile="local"),
        capabilities=FULL_PROFILE.capability_names,
    )
    planned_ids = {probe.probe_id for probe in plan.probes}

    for manifest in catalog.manifests:
        assert planned_ids & {probe.probe_id for probe in manifest.probes}, manifest.capability
        assert {
            edge.probe_id for edge in manifest.integration_edges if edge.required
        } <= planned_ids

    assert {probe.phase for probe in plan.probes} <= {
        "contracts",
        "architecture",
        "local",
        "integration",
    }
    assert all(
        probe.side_effect in {SideEffectClass.NONE, SideEffectClass.READ_ONLY}
        for probe in plan.probes
    )
    assert len(plan.digest) == 64
    assert len(plan.source_fingerprint) == 64


def test_certification_catalog_is_application_neutral() -> None:
    forbidden = ("mort" + "gage", "app/", "configs/", "scripts/")

    for path in ROOT.glob("blueprints/*/*/certification/manifest.json"):
        content = path.read_text(encoding="utf-8").lower()
        assert not any(token in content for token in forbidden), path
