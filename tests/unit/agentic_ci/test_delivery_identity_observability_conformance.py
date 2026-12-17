"""Focused delivery-CI tests for identity-aware evidence and conformance."""

from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

import pytest

from agentic_harness.shared.contracts import EvidenceEnvelope, SafeReference
from agentic_harness_delivery.ci import (
    AdoptionConformancePolicy,
    ArtifactEvidence,
    CheckStatus,
    DependencyDirectionPolicy,
    DependencyEdge,
    DependencySnapshot,
    EvaluationEvidence,
    ReleaseCandidate,
    ReleaseGatePolicy,
    adoption_gate_evidence,
    dependency_direction_gate,
    evidence_redaction_gate,
    evidence_schema_gate,
    full_adoption_gate,
    release_candidate_evidence,
)

ROOT = Path(__file__).parents[3]
CI_SOURCE = ROOT / "blueprints" / "delivery" / "ci" / "src" / "agentic_harness_delivery.ci"


def _reference(*, purpose: str, kind: str, suffix: str) -> SafeReference:
    return SafeReference(
        value=f"hmac-sha256:{suffix * 32}",
        kind=kind,
        purpose=purpose,
        algorithm="hmac-sha256",
        key_version="2026-09",
        purpose_version="v1",
        environment="test",
        security_domain="delivery",
    )


def _candidate() -> ReleaseCandidate:
    return ReleaseCandidate(
        candidate_id="raw-candidate-id",
        source_revision="raw-source-revision",
        policy=ReleaseGatePolicy(policy_id="release-policy@v1"),
        artifacts=(
            ArtifactEvidence(
                artifact_id="application",
                kind="container-image",
                digest="a" * 64,
            ),
        ),
        evaluation=EvaluationEvidence(
            suite="application-release",
            status=CheckStatus.PASSED,
            total_runs=1,
            passed_runs=1,
            total_evaluations=1,
            passed_evaluations=1,
            mean_score=1.0,
        ),
    )


def _complete_manifest() -> dict[str, object]:
    adoption = {
        "installed": True,
        "configured": True,
        "wired": True,
        "tested": True,
        "live_certified": True,
    }
    return {
        "contract": "agentic.harness.adoption@v2",
        "application": "consumer-reference",
        "profile": "complete",
        "capabilities": [
            {"name": "identity", "adoption": adoption},
            {"name": "observability", "adoption": adoption},
            {"name": "ci", "adoption": adoption},
            {"name": "cd", "adoption": adoption},
        ],
        "integrations": [
            {
                "name": "identity-observability",
                "required": True,
                "complete": True,
            },
        ],
        "summary": {"ready": True, "live_certified": True},
    }


def test_release_and_adoption_evidence_use_only_safe_references() -> None:
    references = (
        _reference(purpose="delivery.release", kind="release", suffix="a"),
        _reference(purpose="identity.workload", kind="workload", suffix="b"),
    )
    release = release_candidate_evidence(
        _candidate(),
        references=references,
        event_id="ci-release-evidence-1",
    )
    adoption_check = full_adoption_gate(
        _complete_manifest(),
        policy=AdoptionConformancePolicy(
            policy_id="consumer-full-adoption@v1",
            workload="consumer-reference",
            profile="complete",
            required_capabilities=frozenset({"identity", "observability", "ci", "cd"}),
            required_integrations=frozenset({"identity-observability"}),
            require_live_certification=True,
        ),
    )
    adoption = adoption_gate_evidence(
        adoption_check,
        references=references,
        event_id="ci-adoption-evidence-1",
    )

    rendered = release.model_dump_json() + adoption.model_dump_json()
    assert "raw-candidate-id" not in rendered
    assert "raw-source-revision" not in rendered
    assert "consumer-reference" not in rendered
    assert release.references == references
    assert adoption_check.passed

    raw_reference = references[0].model_copy(update={"algorithm": "raw"})
    with pytest.raises(ValueError, match="raw algorithm"):
        release_candidate_evidence(_candidate(), references=(raw_reference,))


def test_schema_and_redaction_gates_fail_closed_without_leaking_content() -> None:
    safe = release_candidate_evidence(
        _candidate(),
        references=(_reference(purpose="delivery.release", kind="release", suffix="c"),),
        event_id="ci-release-evidence-2",
    )
    unsafe = EvidenceEnvelope.from_mapping(
        event_id="ci-unsafe-evidence-1",
        event_type="delivery.ci.test",
        producer="agentic.ci",
        attributes={"access_token": "Bearer super-secret-token-value"},
    )

    assert evidence_schema_gate((safe,)).passed
    assert evidence_schema_gate(()).status is CheckStatus.FAILED
    redaction = evidence_redaction_gate((safe, unsafe))
    assert redaction.status is CheckStatus.FAILED
    assert "super-secret-token-value" not in redaction.model_dump_json()


def test_dependency_direction_gate_requires_complete_scan_and_no_reverse_imports() -> None:
    policy = DependencyDirectionPolicy(
        policy_id="delivery-boundaries@v1",
        required_source_roots=frozenset(
            {"agentic_harness_delivery.ci", "agentic_harness_delivery.cd"}
        ),
        forbidden_target_roots=frozenset(
            {"app", "agentic", "configs", "deploy", "agentic_harness.shared.identity"}
        ),
    )
    passing = dependency_direction_gate(
        DependencySnapshot(
            scanned_roots=frozenset({"agentic_harness_delivery.ci", "agentic_harness_delivery.cd"}),
            edges=(
                DependencyEdge(
                    source_root="agentic_harness_delivery.ci",
                    target_root="agentic_harness.shared.contracts",
                ),
                DependencyEdge(
                    source_root="agentic_harness_delivery.cd",
                    target_root="agentic_harness.shared.contracts",
                ),
            ),
        ),
        policy=policy,
    )
    failing = dependency_direction_gate(
        DependencySnapshot(
            scanned_roots=frozenset({"agentic_harness_delivery.ci", "agentic_harness_delivery.cd"}),
            edges=(DependencyEdge(source_root="agentic_harness_delivery.ci", target_root="app"),),
        ),
        policy=policy,
    )

    assert passing.passed
    assert failing.status is CheckStatus.FAILED


def test_full_consumer_adoption_is_host_data_not_a_reusable_import() -> None:
    policy = AdoptionConformancePolicy(
        policy_id="consumer-full-adoption@v1",
        workload="consumer-reference",
        profile="complete",
        required_capabilities=frozenset({"identity", "observability", "ci", "cd"}),
        required_integrations=frozenset({"identity-observability"}),
        require_live_certification=True,
    )
    assert full_adoption_gate(_complete_manifest(), policy=policy).passed

    incomplete = _complete_manifest()
    incomplete["summary"] = {"ready": False, "live_certified": False}
    assert full_adoption_gate(incomplete, policy=policy).status is CheckStatus.FAILED

    duplicated = deepcopy(_complete_manifest())
    duplicated["capabilities"].append(duplicated["capabilities"][0])
    assert full_adoption_gate(duplicated, policy=policy).status is CheckStatus.FAILED

    forbidden_roots = {
        "agentic",
        "agentic_harness",
        "agentic_harness.shared.identity",
        "agentic_harness.shared.observability",
        "app",
        "configs",
        "deploy",
    }
    imports: set[str] = set()
    for source in CI_SOURCE.rglob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split(".", 1)[0])
    assert imports.isdisjoint(forbidden_roots)
