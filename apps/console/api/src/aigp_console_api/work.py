"""Durable Console commands and adopter-owned worker ports, independent of providers."""
from __future__ import annotations

import importlib
import os
from collections.abc import Mapping, MutableMapping
from copy import deepcopy
from datetime import UTC, timedelta
from typing import Any, Protocol
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError

from agentic_harness_delivery.deployment import DeploymentReviewReceipt, StepError
from agentic_harness_delivery.deployment.planning import validate_readiness
from aigp_console_api.auth import development_auth
from aigp_console_api.contracts import (
    ConsoleApproval,
    ConsoleEvent,
    ConsoleJob,
    DeploymentReviewProjection,
    EvidenceProjection,
    IdempotencyRecord,
    JobState,
    ReleaseCandidate,
    utc_now,
)
from aigp_console_api.demo_mode import separation_of_duties_waiver
from aigp_console_api.services import _digest
from aigp_console_api.state import ConsoleState


def put_once(mapping: MutableMapping, key: str, value: Any) -> bool:
    """Write the value only if the key is absent; return whether it was written."""
    conditional = getattr(mapping, 'put_if_absent', None)
    if conditional:
        return conditional(key, value)
    if key in mapping:
        return False
    mapping[key] = value
    return True


def replace_version(mapping: MutableMapping, key: str, value: Any, expected: int) -> None:
    """Replace the value only at the expected version (409 otherwise)."""
    conditional = getattr(mapping, 'put_if_version', None)
    if conditional:
        if not conditional(key, value, expected_version=expected):
            raise HTTPException(409, 'This operation changed. Reload before continuing.')
    else:
        if mapping[key].version != expected:
            raise HTTPException(409, 'This operation changed. Reload before continuing.')
        mapping[key] = value


def commit_records(state: ConsoleState, records: tuple) -> None:
    """Commit the command, its first event, and idempotency result together."""
    with state.lock:
        if state.persist_transaction:
            state.persist_transaction(records)
            return
        for field_name, key, _value, expected in records:
            current = getattr(state, field_name).get(key)
            if (expected is None and current is not None) or (
                expected is not None and (current is None or document_version(current) != expected)
            ):
                raise HTTPException(409, "Concurrent command changed. Retry with the same idempotency key.")
        for field_name, key, value, _expected in records:
            getattr(state, field_name)[key] = value


def document_version(value):
    """The value's revision or version, 0 if it has none."""
    return getattr(value, "revision", getattr(value, "version", 0))


def initial_events(job: ConsoleJob, message: str) -> list[ConsoleEvent]:
    """The first event of a new job."""
    return [ConsoleEvent(sequence=1, job_ref=job.job_ref, event_type="job.queued",
                         observed_at=job.created_at, message=message)]


def command_record(job: ConsoleJob, operation: str, detail: Mapping):
    """The command document a worker claims."""
    from aigp_console_api.contracts import WorkerDocument

    ref = "command:" + job.job_ref
    return ("worker_documents", ref, WorkerDocument(
        document_ref=ref, attributes={"operation": operation, "detail": dict(detail)}), None)


def load_extension(name: str):
    """Load the function a module:function environment reference names."""
    reference = os.getenv(name, '')
    module, separator, function = reference.partition(':')
    if not separator or not module or not function:
        raise RuntimeError(f'{name} requires an adopter module:function factory')
    factory = getattr(importlib.import_module(module), function)
    return factory()


class ApprovalIssuer(Protocol):
    """Signs approval decisions."""
    def issue(self, document: dict[str, Any]) -> tuple[str, str]:
        """The issuer reference and the signed proof of the document."""


class WorkerAdapter(Protocol):
    """The adopter worker that certifies, prepares and executes."""
    def certify(self, state: ConsoleState, job: ConsoleJob, detail: Mapping) -> ReleaseCandidate:
        """Certify the job's build as a release candidate."""

    def prepare(self, state: ConsoleState, review: DeploymentReviewProjection) -> DeploymentReviewProjection:
        """Prepare the deployment review."""

    def execute(self, state: ConsoleState, review: DeploymentReviewProjection, approval: ConsoleApproval) -> DeploymentReviewProjection:
        """Execute the approved deployment review."""


def record_event(state: ConsoleState, job: ConsoleJob, message: str, evidence_ref: str | None = None) -> None:
    """Append the next event to the job."""
    events = state.job_events.get(job.job_ref, [])
    state.job_events[job.job_ref] = [*events, ConsoleEvent(
        sequence=len(events) + 1, job_ref=job.job_ref, event_type=f'job.{job.state.value}',
        observed_at=utc_now(), message=message, evidence_ref=evidence_ref,
    )]


def require_review_receipt(review: DeploymentReviewProjection) -> DeploymentReviewReceipt:
    """Validate neutral receipt coverage before granting Console authority.

    The adopter still verifies the signed artifact and complete provider plan
    using the Delivery owner. This checks the facts available in the projection.
    """
    def reject():
        raise HTTPException(409, "Review evidence is incomplete, stale, or mismatched. Prepare a new review.")

    try:
        receipt = DeploymentReviewReceipt.model_validate(review.receipt)
    except ValidationError:
        reject()
    stamp = utc_now()
    if (not review.plan_digest or not review.expires_at
            or review.expires_at.tzinfo is None
            or receipt.receipt_id != review.review_ref
            or receipt.application_id != review.application_ref
            or receipt.intent.target.environment != review.environment
            or not receipt.created_at <= stamp < review.expires_at <= receipt.expires_at):
        reject()
    if tuple(report.check_id for report in receipt.readiness) != tuple(
        requirement.check_id for requirement in receipt.intent.requirements
    ):
        reject()
    try:
        for requirement, report in zip(receipt.intent.requirements, receipt.readiness, strict=True):
            validate_readiness(requirement, report, receipt.intent,
                               now=receipt.created_at.astimezone(UTC))
            if not requirement.recheck_before_each_step:
                validate_readiness(requirement, report, receipt.intent, now=stamp)
    except (StepError, ValueError):
        reject()
    for preview in receipt.previews:
        if (preview.coverage_gaps or preview.target != receipt.intent.target
                or preview.observed_at > receipt.created_at
                or (not receipt.intent.allow_removals and any(effect.action == "remove" for effect in preview.effects))
                or (not receipt.intent.allow_replacements and any(effect.replacement for effect in preview.effects))):
            reject()
    return receipt


class ReviewService:
    """Prepares, approves and executes deployment reviews."""
    def __init__(self, state: ConsoleState, dispatcher, issuer: ApprovalIssuer | None = None):
        self.state, self.dispatcher, self.issuer = state, dispatcher, issuer

    def prepare(self, candidate_ref: str, target_ref: str, actor: str, key: str):
        """Prepare a deployment review of a certified candidate."""
        candidate = self.state.candidates.get(candidate_ref)
        target = self.state.targets.get(target_ref)
        if not candidate or candidate.state != 'certified' or not target:
            raise HTTPException(422, 'A certified candidate and configured target are required.')
        system = self.state.candidate_systems.get(candidate_ref) or self.state.systems.get(candidate.system_ref)
        if not system or system.application_ref != target.application_ref:
            raise HTTPException(422, 'Candidate does not belong to the target application.')
        if candidate.signature_ref == 'signature:local-development:unsigned':
            raise HTTPException(422, 'Reviewed execution requires a signed candidate from an adopter worker.')
        digest = _digest({'candidate': candidate_ref, 'target': target_ref, 'actor': actor})
        record = self.state.idempotency.get(key)
        if record:
            if record.operation != 'review.prepare' or record.request_digest != digest:
                raise HTTPException(409, 'Idempotency key belongs to another request.')
            review = self.state.deployment_reviews[record.result_ref]
            if not self.state.jobs[review.job_ref].provider_request_ref:
                self._dispatch(self.state.jobs[review.job_ref], 'aigp.console.review.requested', {'review_ref': review.review_ref})
            return self.state.deployment_reviews[record.result_ref]
        from aigp_console_api.enterprise import (
            assert_candidate_governance,
            candidate_use_record,
            governance_fence_record,
        )
        candidate, _snapshot, baseline = assert_candidate_governance(self.state, candidate_ref)
        if not development_auth() and not any(
            nomination.candidate_ref == candidate_ref and nomination.target_ref == target_ref
            and nomination.state == "nominated"
            and nomination.governance_digest == baseline.digest
            for nomination in self.state.nominations.values()
        ):
            raise HTTPException(422, "The Builder must nominate this candidate for this target before preparation.")
        now = utc_now()
        review = DeploymentReviewProjection(
            review_ref=f'deployment-review:{uuid4()}', candidate_ref=candidate_ref,
            target_ref=target_ref, application_ref=target.application_ref,
            environment=target.environment, requested_by_ref=actor, job_ref=f'job:{uuid4()}',
            journey_ref=f'journey:{uuid4()}', state='preparing', created_at=now, updated_at=now,
            governance_digest=baseline.digest,
        )
        job = ConsoleJob(job_ref=review.job_ref, kind='deployment-prepare', state=JobState.QUEUED,
                         requested_by_ref=actor, scope_ref=target.environment, journey_ref=review.journey_ref,
                         created_at=now, updated_at=now)
        operation = 'aigp.console.review.requested'
        detail = {'review_ref': review.review_ref, 'job_ref': job.job_ref}
        commit_records(self.state, (
            governance_fence_record(self.state, target.application_ref),
            candidate_use_record(self.state, candidate_ref),
            ("idempotency", key, IdempotencyRecord(
                idempotency_key=key, operation='review.prepare', request_digest=digest,
                result_ref=review.review_ref, created_at=now,
            ), None),
            ("deployment_reviews", review.review_ref, review, None),
            ("jobs", job.job_ref, job, None),
            ("job_events", job.job_ref, initial_events(job, "Deployment preparation queued."), None),
            command_record(job, operation, detail),
        ))
        self._dispatch(job, 'aigp.console.review.requested', {'review_ref': review.review_ref})
        return self.state.deployment_reviews[review.review_ref]

    def approve(self, ref: str, digest: str, actor: str, decision: str, request_ref: str):
        """Record the decision on the review at its digest."""
        from aigp_console_api.enterprise import governance_fence_record
        original = self.state.deployment_reviews.get(ref)
        if original is None:
            raise HTTPException(404, "Deployment review not found.")
        fence = governance_fence_record(self.state, original.application_ref)
        review = self._ready(ref, digest, 'ready')
        # Separation of duties (plan WP CON-1, T6 part 1): the preparer never approves, unless the profile turns it off.
        waiver = separation_of_duties_waiver(actor == review.requested_by_ref, HTTPException(
            403, {"code": "separation_of_duties", "message": "The preparer cannot approve this review."}))
        if self.issuer is None:
            raise HTTPException(503, 'Approval issuer is not configured.')
        stamp = utc_now()
        document = dict(approval_ref=f'approval:{uuid4()}', review_ref=ref, plan_digest=digest,
                        actor_ref=actor, authorization_decision_ref=decision,
                        authentication_request_ref=request_ref, approved_at=stamp.isoformat(),
                        expires_at=min(review.expires_at, stamp + timedelta(minutes=10)).isoformat(),
                        separation_of_duties=waiver)
        normalized = ConsoleApproval(**document, issuer_ref="pending", proof="pending")
        document = normalized.model_dump(mode="json", exclude={"issuer_ref", "proof"})
        issuer, proof = self.issuer.issue(document)
        approval = ConsoleApproval(**document, issuer_ref=issuer, proof=proof)
        updated = review.model_copy(update={'state': 'approved', 'updated_at': stamp, 'version': review.version + 1})
        commit_records(self.state, (
            fence,
            ("approvals", ref, approval, None),
            ("deployment_reviews", ref, updated, review.version),
        ))
        return updated

    def execute(self, ref: str, digest: str, actor: str, key: str):
        """Execute the approved review."""
        review = self.state.deployment_reviews.get(ref)
        if not review:
            raise HTTPException(404, 'Deployment review not found.')
        request_digest = _digest({'review': ref, 'plan': digest, 'actor': actor})
        existing = self.state.idempotency.get(key)
        if existing:
            if existing.operation != 'review.execute' or existing.request_digest != request_digest:
                raise HTTPException(409, 'Idempotency key belongs to another request.')
            job = self.state.jobs[review.job_ref]
            if job.state is JobState.QUEUED and not job.provider_request_ref:
                self._dispatch(job, 'aigp.console.execution.requested', {'review_ref': ref})
            return review
        review = self._ready(ref, digest, 'approved')
        approval = self.state.approvals.get(ref)
        if not approval or approval.expires_at <= utc_now() or approval.plan_digest != digest:
            raise HTTPException(409, 'Approval is missing, stale, or bound to another plan.')
        now = utc_now()
        job = ConsoleJob(job_ref=f'job:{uuid4()}', kind='deployment-execute', state=JobState.QUEUED,
                         requested_by_ref=actor, scope_ref=review.environment, journey_ref=review.journey_ref,
                         created_at=now, updated_at=now)
        updated = review.model_copy(update={'state': 'executing', 'job_ref': job.job_ref,
                                           'updated_at': now, 'version': review.version + 1})
        operation = 'aigp.console.execution.requested'
        detail = {'review_ref': ref, 'job_ref': job.job_ref}
        from aigp_console_api.enterprise import governance_fence_record
        commit_records(self.state, (
            governance_fence_record(self.state, review.application_ref),
            ("deployment_reviews", ref, updated, review.version),
            ("jobs", job.job_ref, job, None),
            ("idempotency", key, IdempotencyRecord(idempotency_key=key, operation='review.execute',
                request_digest=request_digest, result_ref=ref, created_at=now), None),
            ("job_events", job.job_ref, initial_events(job, "Approved deployment execution queued."), None),
            command_record(job, operation, detail),
        ))
        self._dispatch(job, 'aigp.console.execution.requested', {'review_ref': ref})
        return self.state.deployment_reviews[ref]

    def _ready(self, ref: str, digest: str, expected_state: str):
        review = self.state.deployment_reviews.get(ref)
        if not review:
            raise HTTPException(404, 'Deployment review not found.')
        if ref in self.state.archives:
            raise HTTPException(409, "This deployment review is archived.")
        from aigp_console_api.enterprise import assert_candidate_governance
        _candidate, _system, baseline = assert_candidate_governance(self.state, review.candidate_ref)
        if review.governance_digest is not None and review.governance_digest != baseline.digest:
            raise HTTPException(409, "Enterprise controls changed. Nominate and prepare a fresh review.")
        if review.state != expected_state or review.plan_digest != digest:
            raise HTTPException(409, 'Review state or plan digest changed. Prepare and approve the exact plan.')
        if not development_auth() and not any(
            item.candidate_ref == review.candidate_ref and item.target_ref == review.target_ref and item.state == "nominated"
            for item in self.state.nominations.values()
        ):
            raise HTTPException(409, "Nomination was retired. A fresh active nomination is required.")
        require_review_receipt(review)
        return review

    def _dispatch(self, job: ConsoleJob, operation: str, detail: dict):
        if self.dispatcher is None:
            raise HTTPException(503, 'An adopter worker dispatcher is required.')
        try:
            provider_ref = self.dispatcher.dispatch(operation=operation, detail={**detail, 'job_ref': job.job_ref})
            latest = self.state.jobs[job.job_ref]
            replace_version(self.state.jobs, job.job_ref, latest.model_copy(update={'provider_request_ref': provider_ref}), latest.version)
        except Exception as error:
            raise HTTPException(503, 'Dispatch could not be confirmed. Retry with the same idempotency key.') from error


class ConsoleWorker:
    """Claim once; unknown running outcomes require reconciliation instead of replay."""
    def __init__(self, state: ConsoleState, adapter: WorkerAdapter):
        self.state, self.adapter = state, adapter

    def handle(self, operation: str, detail: Mapping):
        """Handle one worker operation for its job."""
        job = self.state.jobs.get(str(detail['job_ref']))
        if job is None:
            raise RuntimeError('Command projection is not yet available; retry delivery')
        if job.state in {JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED}:
            return
        command = self.state.worker_documents.get("command:" + job.job_ref)
        if command is None or command.attributes != {"operation": operation, "detail": dict(detail)}:
            raise ValueError("Worker payload does not match the durable command")
        if job.state is JobState.RUNNING:
            raise RuntimeError('Previously started job requires reconciliation; do not replay provider mutation')
        running = job.model_copy(update={'state': JobState.RUNNING, 'version': job.version + 1, 'updated_at': utc_now(), 'progress': 10})
        replace_version(self.state.jobs, job.job_ref, running, job.version)
        record_event(self.state, running, 'Worker started and claimed the command.')
        review = None
        try:
            if operation == 'aigp.console.ci.requested':
                from aigp_console_api.enterprise import assert_profile_governance, governance
                manifest = self.state.systems.get(detail["system_ref"])
                if manifest is None:
                    raise ValueError("CI composition is unavailable")
                profile = self.state.profiles[detail["control_profile_ref"]]
                assert_profile_governance(self.state, profile, application_ref=manifest.application_ref)
                baseline = governance(self.state, manifest.application_ref)
                if detail.get("governance_digest") is not None and detail["governance_digest"] != baseline.digest:
                    raise ValueError("Enterprise controls changed after CI submission")
                if detail.get("build_setup_digest") is not None:
                    current_setup = self.state.build_setups.get(manifest.system_ref)
                    if current_setup is None or current_setup.digest != detail["build_setup_digest"]:
                        raise ValueError("Build setup changed after CI submission")
                candidate = self.adapter.certify(self.state, running, detail)
                candidate = finalize_certification(self.state, running, detail, candidate)
                refs, outcome = candidate.evidence_refs, 'certified'
            elif operation in {'aigp.console.review.requested', 'aigp.console.execution.requested'}:
                review = self.state.deployment_reviews[str(detail['review_ref'])]
                if review.job_ref != job.job_ref:
                    raise ValueError('Job does not own this review phase')
                from aigp_console_api.enterprise import assert_candidate_governance
                _candidate, _system, baseline = assert_candidate_governance(self.state, review.candidate_ref)
                if review.governance_digest is not None and review.governance_digest != baseline.digest:
                    raise ValueError("Enterprise controls changed after deployment preparation")
                if operation == 'aigp.console.review.requested':
                    updated = self.adapter.prepare(self.state, review)
                else:
                    # Queue delay must not extend the authority granted at API
                    # submission. Provider-specific signature verification and
                    # readiness remain the adopter's responsibility.
                    stamp = utc_now()
                    approval = self.state.approvals.get(review.review_ref)
                    if (review.state != "executing" or not review.receipt
                            or not review.plan_digest or not review.expires_at
                            or review.expires_at.tzinfo is None
                            or review.expires_at <= stamp):
                        raise ValueError("Queued deployment review is missing or expired")
                    if (approval is None or approval.review_ref != review.review_ref
                            or approval.plan_digest != review.plan_digest
                            or approval.expires_at.tzinfo is None
                            or approval.expires_at <= stamp):
                        raise ValueError("Queued deployment approval is missing, expired, or mismatched")
                    require_review_receipt(review)
                    updated = self.adapter.execute(self.state, review, approval)
                updated = finalize_review_result(self.state, running, review, operation, updated)
                refs, outcome = updated.evidence_refs, updated.state
            else:
                raise ValueError('No worker owns this operation')
            completed = running.model_copy(update={'state': JobState.SUCCEEDED, 'version': running.version + 1,
                'progress': 100, 'terminal_outcome': outcome, 'evidence_refs': refs, 'updated_at': utc_now()})
            replace_version(self.state.jobs, job.job_ref, completed, running.version)
            record_event(self.state, completed, f'Worker completed: {outcome}.', refs[-1] if refs else None)
        except Exception as error:
            failure_ref = f"evidence:worker-failure:{uuid4()}"
            self.state.evidence[failure_ref] = EvidenceProjection(
                evidence_ref=failure_ref, journey_ref=job.journey_ref, category="Required worker checks",
                outcome="failed", producer="console-worker", observed_at=utc_now(),
                attributes={"operation": operation, "reason_code": "ADOPTER_CHECK_FAILED",
                            "error_type": type(error).__name__,
                            "guidance": "Check the adoption's supported composition and bindings. Reconcile provider state before retrying an execution."},
            )
            if review:
                failed = review.model_copy(update={'state': 'failed', 'version': review.version + 1,
                    'updated_at': utc_now(), 'failure': 'Worker could not complete required checks. Inspect evidence; reconcile provider state before retrying execution.'})
                replace_version(self.state.deployment_reviews, review.review_ref, failed, review.version)
            failed_job = running.model_copy(update={'state': JobState.FAILED, 'version': running.version + 1,
                'progress': 100, 'terminal_outcome': 'failed', 'updated_at': utc_now(),
                'evidence_refs': (*running.evidence_refs, failure_ref)})
            replace_version(self.state.jobs, job.job_ref, failed_job, running.version)
            record_event(self.state, failed_job, 'Required checks failed. No successful outcome was certified.', failure_ref)
            raise


def finalize_certification(state: ConsoleState, job: ConsoleJob, detail: Mapping, candidate: ReleaseCandidate) -> ReleaseCandidate:
    """Commit only a source-bound certified result owned by the durable command.

    Trusted asynchronous bridges use this same finalizer after validating their
    external-operation callback. This does not resume or replay provider work.
    """
    durable = state.worker_documents.get("command:" + job.job_ref)
    current_job = state.jobs.get(job.job_ref)
    if (durable is None or durable.attributes != {"operation": "aigp.console.ci.requested", "detail": dict(detail)}
            or current_job is None or current_job.state is not JobState.RUNNING
            or current_job.version != job.version):
        raise ValueError("Certification continuation does not own its current durable command")
    from aigp_console_api.enterprise import assert_profile_governance, governance
    manifest = state.systems.get(detail["system_ref"])
    if manifest is None:
        raise ValueError("CI composition is unavailable")
    profile = state.profiles[detail["control_profile_ref"]]
    assert_profile_governance(state, profile, application_ref=manifest.application_ref)
    baseline = governance(state, manifest.application_ref)
    if detail.get("governance_digest") is not None and detail["governance_digest"] != baseline.digest:
        raise ValueError("Enterprise controls changed before certification completion")
    candidate = ReleaseCandidate.model_validate(candidate.model_dump(mode="json"))
    if (candidate.state != "certified" or candidate.system_ref != detail["system_ref"]
        or candidate.system_digest != detail["system_digest"]
        or candidate.control_profile_ref != detail["control_profile_ref"]
        or candidate.control_profile_digest != detail["control_profile_digest"]
        or candidate.source_revision != detail["source_revision"]
        or candidate.ci_profile_ref != detail["ci_profile_ref"]):
        raise ValueError("Worker candidate differs from the submitted composition")
    if detail.get("build_setup_digest") is not None:
        from aigp_console_api.operations_contracts import BuildSetup
        setup = BuildSetup.model_validate(detail["build_setup"])
        current_setup = state.build_setups.get(manifest.system_ref)
        if (setup.digest != detail["build_setup_digest"] or candidate.build_setup_digest != setup.digest
            or current_setup is None or current_setup.digest != setup.digest):
            raise ValueError("Worker candidate differs from the reviewed Build setup")
        if candidate.build_setup_snapshot is not None and candidate.build_setup_snapshot.model_dump(mode="json") != setup.model_dump(mode="json"):
            raise ValueError("Worker candidate differs from the reviewed Build setup snapshot")
        selected = {("gate_ref", ref) for ref in setup.required_gate_refs} | {("evaluation_profile_ref", ref) for ref in setup.evaluation_profile_refs}
        proven = {(field, evidence.attributes[field]) for ref in candidate.evidence_refs
                  if (evidence := state.evidence.get(ref)) is not None and evidence.outcome == "passed"
                  and evidence.journey_ref == job.journey_ref and evidence.attributes.get("build_setup_digest") == setup.digest
                  for field in ("gate_ref", "evaluation_profile_ref") if field in evidence.attributes}
        if not selected.issubset(proven):
            raise ValueError("Selected required CI gates or evaluations lack matching passed evidence")
        from aigp_console_api.contracts import CIGateOutcome
        outcomes = []
        for field, ref in sorted(selected):
            matching = [state.evidence[key] for key in candidate.evidence_refs
                        if key in state.evidence and state.evidence[key].outcome == "passed"
                        and state.evidence[key].journey_ref == job.journey_ref
                        and state.evidence[key].attributes.get("build_setup_digest") == setup.digest
                        and state.evidence[key].attributes.get(field) == ref]
            outcomes.append(CIGateOutcome(check_ref=ref, kind="ci" if field == "gate_ref" else "evaluation",
                state="passed", evidence_refs=tuple(item.evidence_ref for item in matching),
                observed_at=max(item.observed_at for item in matching)))
        candidate = candidate.model_copy(update={"gate_outcomes": tuple(outcomes)})
        from aigp_console_api.contracts import BuildSetupSnapshot
        candidate = candidate.model_copy(update={
            "build_setup_snapshot": BuildSetupSnapshot.model_validate(setup.model_dump(mode="json")),
        })
    elif candidate.build_setup_digest is not None:
        raise ValueError("Worker returned an unsubmitted Build setup")
    elif candidate.build_setup_snapshot is not None:
        raise ValueError("Worker returned an unsubmitted Build setup snapshot")
    if detail.get("owner_configuration_digest"):
        from aigp_console_api.control_configuration import certification_configuration
        owner_inputs = certification_configuration(state, manifest.application_ref)
        if (owner_inputs.get("owner_configuration_digest") != detail["owner_configuration_digest"]
            or owner_inputs.get("owner_configurations") != detail.get("owner_configurations")):
            raise ValueError("Owner configuration changed or differs from the reviewed certification input")
        proven = any(
            (evidence := state.evidence.get(ref)) is not None
            and evidence.outcome == "passed" and evidence.journey_ref == job.journey_ref
            and evidence.attributes.get("owner_configuration_digest") == detail["owner_configuration_digest"]
            for ref in candidate.evidence_refs
        )
        if not proven:
            raise ValueError("Adopter CI has not evidenced validation of the reviewed owner configuration")
        candidate = candidate.model_copy(update={
            "owner_configuration_digest": detail["owner_configuration_digest"],
            "owner_configuration_snapshot": deepcopy(detail["owner_configurations"]),
        })
    elif candidate.owner_configuration_digest or candidate.owner_configuration_snapshot:
        raise ValueError("Worker returned unsubmitted owner configuration")
    candidate = candidate.model_copy(update={"governance_digest": baseline.digest})
    from aigp_console_api.contracts import AgenticSystemManifest
    snapshot = AgenticSystemManifest.model_validate(detail.get("system_manifest", manifest.model_dump(mode="json")))
    if snapshot.digest != candidate.system_digest:
        raise ValueError("Certified composition snapshot differs from candidate")
    from aigp_console_api.marketplace import certify_lineage

    candidate = certify_lineage(state, job, detail, candidate)
    commit_records(state, (
        ("candidates", candidate.candidate_ref, candidate, None),
        ("candidate_systems", candidate.candidate_ref, snapshot, None),
    ))
    for key, record in state.idempotency.items():
        if record.operation == 'build.submit_ci' and record.result_ref == job.job_ref:
            state.idempotency[key] = record.model_copy(update={'secondary_ref': candidate.candidate_ref})
    return candidate


def finalize_review_result(state: ConsoleState, job: ConsoleJob, review: DeploymentReviewProjection,
                          operation: str, updated: DeploymentReviewProjection) -> DeploymentReviewProjection:
    """Apply the same reviewed-result ownership and conditional commit checks."""
    durable = state.worker_documents.get("command:" + job.job_ref)
    current_job = state.jobs.get(job.job_ref)
    if (durable is None or durable.attributes.get("operation") != operation
            or durable.attributes.get("detail") != {"review_ref": review.review_ref, "job_ref": job.job_ref}
            or current_job is None or current_job.state is not JobState.RUNNING
            or current_job.version != job.version or review.job_ref != job.job_ref):
        raise ValueError("Review continuation does not own its current durable command")
    from aigp_console_api.enterprise import assert_candidate_governance
    _candidate, _system, baseline = assert_candidate_governance(state, review.candidate_ref)
    if review.governance_digest is not None and review.governance_digest != baseline.digest:
        raise ValueError("Enterprise controls changed before reviewed result completion")
    updated = DeploymentReviewProjection.model_validate(updated.model_dump(mode="json"))
    expected = "ready" if operation == 'aigp.console.review.requested' else "verified"
    if updated.state != expected:
        raise ValueError("Adopter did not produce the required reviewed outcome")
    if any(getattr(updated, field) != getattr(review, field) for field in (
        "review_ref", "candidate_ref", "target_ref", "environment", "application_ref",
        "requested_by_ref", "job_ref", "journey_ref", "created_at",
    )):
        raise ValueError("Worker result changed the reviewed command's ownership or bindings")
    if operation == 'aigp.console.review.requested':
        require_review_receipt(updated)
    elif any(getattr(updated, field) != getattr(review, field) for field in (
        "plan_digest", "receipt", "expires_at", "governance_digest",
    )):
        raise ValueError("Worker execution result changed the approved plan or receipt")
    updated = updated.model_copy(update={'version': review.version + 1, 'updated_at': utc_now()})
    replace_version(state.deployment_reviews, review.review_ref, updated, review.version)
    return updated
