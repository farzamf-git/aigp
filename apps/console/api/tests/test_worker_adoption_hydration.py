"""Fresh hosted workers use current adopter registries without seeding durable state."""
import json
from datetime import timedelta

import pytest

from agentic_harness_delivery.deployment import DeploymentReviewReceipt
from aigp_console_api import adoption, operations
from aigp_console_api.contracts import BuildSetupSnapshot, ReleaseCandidate, utc_now
from aigp_console_api.operations_contracts import BuildSetupUpdate
from aigp_console_api.providers.aws import reference
from aigp_console_api.state import ConsoleState
from aigp_console_api.work import ReviewService


class NoWrites(dict):
    """Model an API-owned durable partition accessible only for worker reads."""
    def __setitem__(self, key, value):
        pytest.fail("Worker adoption hydration attempted a persisted projection write")

    def put_if_absent(self, key, value):
        pytest.fail("Worker adoption hydration attempted a conditional persisted write")


@pytest.mark.parametrize("choice_removed", [False, True])
def test_fresh_worker_revalidates_registered_setup_without_reseeding_history(monkeypatch, choice_removed):
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    monkeypatch.setenv("AIGP_CONSOLE_SOURCE_REVISION", "commit:published-sdk")
    monkeypatch.setenv("AIGP_CONSOLE_ADOPTION_FACTORY", "fixture:registered-adoption")
    state = ConsoleState()
    bundle = reference.adoption_factory()
    adoption.apply_adoption_bundle(state, bundle)
    original = state.systems["system:reference"]
    profile = state.profiles[original.control_profile_ref].model_copy(update={"version": 3})
    state.profiles[profile.ref] = profile
    system = original.model_copy(update={"version": 8, "control_profile_ref": profile.ref,
                                         "control_profile_digest": profile.digest})
    state.systems[system.system_ref] = system
    state.activations[system.application_ref] = state.activations[system.application_ref].model_copy(
        update={"profile_ref": profile.ref, "digest": profile.digest})
    setup = operations.save_build_setup(state, system, BuildSetupUpdate(
        expected_version=0, use_case="Published SDK reference delivery", owner_ref="team:platform",
        runtime_ref="runtime:python@1", sdk_ref="sdk:aigp-python@0.2.1",
        orchestration_ref="orchestration:reference-digest@1", identity_ref="identity:worker@1",
        required_gate_refs=("ci:reference@1",), evaluation_profile_refs=("evaluation:reference@1",),
    ), "actor:builder").setup
    candidate = ReleaseCandidate(
        candidate_ref="candidate:registered", release_id="release:registered",
        system_ref=system.system_ref, system_digest=system.digest,
        control_profile_ref=profile.ref, control_profile_digest=profile.digest,
        source_revision="commit:published-sdk", signature_ref="issuer:signed",
        ci_profile_ref="ci:reference@1", state="certified", created_at=utc_now(),
        evidence_refs=(), build_setup_digest=setup.digest,
        build_setup_snapshot=BuildSetupSnapshot.model_validate(setup.model_dump(mode="json")),
    )
    state.candidates[candidate.candidate_ref] = candidate
    state.candidate_systems[candidate.candidate_ref] = system
    commands = []

    class Dispatcher:
        def dispatch(self, *, operation, detail):
            commands.append({"detail-type": operation, "detail": detail})
            return "provider:queued"

    review = ReviewService(state, Dispatcher()).prepare(
        candidate.candidate_ref, "target:reference", "actor:operator", "prepare:registered")
    # Durable reloads preserve reviewed records but not process-local registries.
    state.configured_build_choices.clear()
    state.source_revisions.clear()
    protected = ("scopes", "profiles", "systems", "activations", "targets", "health", "reviews")
    snapshots = {name: dict(getattr(state, name)) for name in protected}
    for name in protected:
        setattr(state, name, NoWrites(getattr(state, name)))
    if choice_removed:
        bundle["build_choices"][system.application_ref]["orchestration_refs"] = ["orchestration:replacement@1"]
    loaded = []

    def factory(ref):
        loaded.append(ref)
        return lambda: bundle

    monkeypatch.setattr(adoption, "load_adoption_factory", factory)
    monkeypatch.setattr(reference, "state_from_environment", lambda: state)
    prepared = []

    class Adapter:
        def prepare(self, worker_state, request):
            prepared.append(request.review_ref)
            assert worker_state.configured_build_choices[system.application_ref].orchestration_refs == (
                "orchestration:reference-digest@1",)
            stamp = utc_now()
            proof = {"ref": "fixture:proof", "digest": "a" * 64}
            target = {"provider": "fixture", "scope_ref": "fixture:provider",
                      "environment": request.environment, "regions": ["fixture-region"],
                      "principal_ref": "actor:worker"}
            receipt = DeploymentReviewReceipt.model_validate({
                "receipt_id": request.review_ref, "intent_plan_digest": "b" * 64,
                "application_id": request.application_ref,
                "intent": {"release": proof, "target": target, "verification": proof, "recovery": proof},
                "previews": [{"step_id": "step:fixture", "resource_id": "resource:fixture",
                              "target": target, "adapter_id": "adapter:fixture",
                              "inputs_digest": "c" * 64, "execution_ref": "operation:fixture",
                              "baseline": proof, "provider_evidence": proof, "observed_at": stamp}],
                "created_at": stamp, "expires_at": stamp + timedelta(minutes=10),
            })
            return request.model_copy(update={"state": "ready", "plan_digest": "a" * 64,
                                               "receipt": receipt, "expires_at": receipt.expires_at})

    monkeypatch.setattr(reference, "load_extension", lambda _: Adapter())
    result = reference.handler({"Records": [{"messageId": "message:prepare", "body": json.dumps(commands[0])}]}, None)
    assert loaded == ["fixture:registered-adoption"]
    assert state.source_revisions["repository"] == "commit:published-sdk"
    for name in protected:
        assert dict(getattr(state, name)) == snapshots[name]
    assert state.systems[system.system_ref].version == 8
    assert state.activations[system.application_ref].profile_ref == profile.ref
    assert state.build_setups[system.system_ref] == setup
    if choice_removed:
        assert result == {"batchItemFailures": [{"itemIdentifier": "message:prepare"}]}
        assert prepared == [] and state.deployment_reviews[review.review_ref].state == "failed"
        evidence = state.evidence[state.jobs[review.job_ref].evidence_refs[-1]]
        assert evidence.attributes["error_type"] == "HTTPException"
    else:
        assert result == {"batchItemFailures": []}
        assert prepared == [review.review_ref]
        assert state.deployment_reviews[review.review_ref].state == "ready"
        assert state.jobs[review.job_ref].state == "succeeded"
