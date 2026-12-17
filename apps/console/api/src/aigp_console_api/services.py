"""Console use-case services that compose owner contracts."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from fastapi import HTTPException, status
from pydantic import ValidationError

from agentic_harness.control_plane.routing import (
    AvailabilityAction,
    TargetAvailabilityOverride,
)
from agentic_harness.core import ControlProfileManifest
from agentic_harness_delivery.cd import PromotionState
from aigp_console_api.contracts import (
    AgenticSystemManifest,
    ConsoleEvent,
    ConsoleJob,
    ControlActivation,
    ControlDraft,
    ControlEvent,
    ControlImpact,
    ControlSimulation,
    ControlSimulationFinding,
    EvidenceProjection,
    IdempotencyRecord,
    JobState,
    OperationalSummary,
    PromotionProjection,
    ReleaseCandidate,
    SystemValidation,
    ValidationFinding,
    WorkerDocument,
    utc_now,
)
from aigp_console_api.integrations import WorkRequestDispatcher
from aigp_console_api.state import ConsoleState


def _ref(prefix: str) -> str:
    return f"{prefix}:{uuid4()}"


def _digest(document: dict[str, object]) -> str:
    encoded = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


class ControlService:
    """Control drafts, simulation, impact, activation and rollback."""
    def __init__(self, state: ConsoleState, *, bundle_publisher=None) -> None:
        self._state = state
        # Hosted Consoles always publish (``publisher_from_environment`` fails
        # closed); local development state records activations only.
        self._bundle_publisher = bundle_publisher

    def _bundle_records(self, manifest: ControlProfileManifest, activation: ControlActivation,
                        catalog=None, rules=None, expected_head_version: int | None = None,
                        reason: str | None = None) -> tuple:
        from aigp_console_api.control_bundles import GuardrailSwitchUnset, HeadMoved

        moved = HTTPException(status.HTTP_409_CONFLICT,
                              "The control bundle head moved since you edited. Reload and enforce again.")
        if self._bundle_publisher is None:
            if catalog is not None or rules is not None:
                raise HTTPException(status.HTTP_409_CONFLICT, "This Console publishes no Control bundle.")
            if expected_head_version not in (None, 0):  # no publisher: no head exists
                raise moved
            return ()
        try:
            head = self._bundle_publisher.head_record(
                self._state, manifest=manifest, activation_version=activation.version, catalog=catalog,
                rules=rules, expected_version=expected_head_version, **self._hub(manifest, catalog=catalog))
            from aigp_console_api.spokes import recheck_records

            return (head, self._bundle_publisher.receipt_record(
                self._state, head[2], approver=activation.activated_by_ref, reason=reason),
                *recheck_records(self._state, self._bundle_publisher, head[2]))  # T10.5: same commit as the head
        except HeadMoved:
            raise moved from None
        except GuardrailSwitchUnset as error:  # hub-publish never writes a hub head with Guardrails unset
            raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None

    def _hub_parent(self, manifest: ControlProfileManifest) -> ControlProfileManifest | None:
        """The one hub profile a spoke profile inherits from (CTL-2: one parent level)."""
        if not manifest.parent_profile_refs:
            return None
        if len(manifest.parent_profile_refs) != 1:
            raise HTTPException(422, "A spoke Control profile inherits from exactly one hub profile.")
        parent = self._state.profiles.get(manifest.parent_profile_refs[0])
        if parent is None:
            raise HTTPException(422, "The hub profile is not an activated Control profile.")
        if parent.parent_profile_refs:
            raise HTTPException(422, "Control profiles inherit one level only: hub, then spoke.")
        active = self._state.activations.get(parent.scope_ref)
        if active is None or active.profile_ref != parent.ref:  # I6: never resolve on a stale hub
            raise HTTPException(409, "The spoke names a hub profile that is not the hub's active profile.")
        return parent

    def _hub(self, manifest: ControlProfileManifest, *, catalog=None) -> dict:
        """``hub_ref``, plus the loaded hub pair when the hub published a catalog (the spoke gate)."""
        parent = self._hub_parent(manifest)
        if parent is None:
            return {}
        head = self._state.control_bundle_heads.get(parent.scope_ref)
        if head is None or head.profile_ref != parent.ref:
            raise HTTPException(409, "The hub has no published bundle for its active profile.")
        if head.catalog is None:
            if catalog is not None:
                raise HTTPException(409, "The hub has no published control catalog.")
            return {"hub_ref": head.bundle_ref}
        return {"hub": self._bundle_publisher.read_pair(head)}

    def create_draft(self, manifest: ControlProfileManifest) -> ControlDraft:
        """Create a draft after the governance check."""
        from aigp_console_api.enterprise import assert_profile_governance
        assert_profile_governance(self._state, manifest)
        draft = ControlDraft(
            draft_ref=_ref("control-draft"),
            revision=1,
            manifest=manifest,
            effective_digest=self._resolve(manifest)[1],
            updated_at=utc_now(),
        )
        with self._state.lock:
            self._state.drafts[draft.draft_ref] = draft
        return draft

    def update_draft(
        self,
        draft_ref: str,
        *,
        manifest: ControlProfileManifest,
        expected_revision: int,
    ) -> ControlDraft:
        """Replace the draft's manifest at the expected revision."""
        from aigp_console_api.enterprise import assert_profile_governance
        assert_profile_governance(self._state, manifest)
        with self._state.lock:
            current = self._state.drafts.get(draft_ref)
            if current is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "control draft not found")
            if current.revision != expected_revision:
                raise HTTPException(status.HTTP_409_CONFLICT, "control draft revision conflict")
            updated = ControlDraft(
                draft_ref=draft_ref,
                revision=current.revision + 1,
                manifest=manifest,
                effective_digest=self._resolve(manifest)[1],
                updated_at=utc_now(),
            )
            conditional_put = getattr(self._state.drafts, "put_if_version", None)
            if conditional_put is not None:
                if not conditional_put(
                    draft_ref,
                    updated,
                    expected_version=expected_revision,
                ):
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        "control draft revision conflict",
                    )
            else:
                self._state.drafts[draft_ref] = updated
            return updated

    def _resolve(self, manifest: ControlProfileManifest) -> tuple[ControlProfileManifest, str]:
        """The effective profile and its digest: the manifest itself, or a spoke merged onto its hub."""
        self._assert_acyclic(manifest, path=())
        parent = self._hub_parent(manifest)
        if parent is None:
            return manifest, manifest.digest
        from aigp_console_api.spokes import resolve_profile

        merged, findings = resolve_profile(parent, manifest)
        if findings:  # the deterministic contradiction check is the gate (L5)
            raise HTTPException(422, {"code": "spoke_contradicts_hub", "findings": [
                item.model_dump(mode="json") for item in findings]})
        # The digest binds the hub version too, so Confirm on a moved hub is a 409 (S2).
        return merged, _digest({"profile": merged.model_dump(mode="json"), "hub_profile_ref": parent.ref})

    def effective(self, draft_ref: str) -> ControlDraft:
        """The draft, or 404."""
        draft = self._state.drafts.get(draft_ref)
        if draft is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "control draft not found")
        merged, digest = self._resolve(draft.manifest)
        return draft.model_copy(update={"manifest": merged, "effective_digest": digest})

    def simulate(self, draft_ref: str) -> ControlSimulation:
        """Simulate the draft's capability checks."""
        draft = self.effective(draft_ref)
        checks = {
            "identity": draft.manifest.identity_profile_ref,
            "contracts": draft.manifest.contract_profile_refs,
            "policies": draft.manifest.policy_profile_refs,
            "observability": draft.manifest.observability_profile_ref,
            "health": draft.manifest.health_profile_ref,
            "ci": draft.manifest.ci_profile_ref,
            "cd": draft.manifest.cd_profile_ref,
        }
        findings = tuple(
            ControlSimulationFinding(
                capability=capability,
                outcome="passed" if reference else "failed",
                reason_code="BOUND" if reference else "REQUIRED_PROFILE_MISSING",
            )
            for capability, reference in checks.items()
        )
        from aigp_console_api.enterprise import profile_governance_findings
        findings = (*findings, *(
            ControlSimulationFinding(
                capability=field, outcome="failed", reason_code="UNIVERSAL_CONTROL_REQUIRED",
            ) for field in profile_governance_findings(self._state, draft.manifest)
        ))
        outcome = "passed" if all(finding.outcome == "passed" for finding in findings) else "failed"
        return ControlSimulation(
            draft_ref=draft_ref,
            effective_digest=draft.effective_digest,
            outcome=outcome,
            findings=findings,
            observed_at=utc_now(),
        )

    def impact(self, draft_ref: str) -> ControlImpact:
        """Systems and deployments the draft would affect."""
        draft = self.effective(draft_ref)
        affected_systems = tuple(
            item.system_ref
            for item in self._state.systems.values()
            if item.application_ref == draft.manifest.scope_ref
            or item.environment == draft.manifest.scope_ref
        )
        affected_candidates = tuple(
            item.candidate_ref
            for item in self._state.candidates.values()
            if item.system_ref in affected_systems
        )
        blockers = tuple(
            f"candidate:{candidate_ref}:requires-recertification"
            for candidate_ref in affected_candidates
        )
        return ControlImpact(
            draft_ref=draft_ref,
            effective_digest=draft.effective_digest,
            affected_system_refs=affected_systems,
            affected_candidate_refs=affected_candidates,
            blockers=blockers,
            observed_at=utc_now(),
        )

    def activate(
        self,
        draft_ref: str,
        *,
        expected_digest: str,
        activated_by_ref: str,
        authorization_decision_ref: str,
        catalog=None,
        rules=None,
        expected_head_version: int | None = None,
        reason: str | None = None,
    ) -> ControlActivation:
        """Activate the draft by digest; with a publisher wired, publish its bundle head in the same commit."""
        simulation = self.simulate(draft_ref)
        if simulation.outcome != "passed":
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "simulation failed")
        draft = self._state.drafts[draft_ref]
        if (
            draft.effective_digest != expected_digest
            or self.effective(draft_ref).effective_digest != expected_digest
            or simulation.effective_digest != expected_digest
        ):
            raise HTTPException(status.HTTP_409_CONFLICT, "control digest changed")
        with self._state.lock:
            from aigp_console_api.enterprise import (
                assert_control_change_available,
                governance_fence_record,
            )
            fence = governance_fence_record(self._state, draft.manifest.scope_ref)
            from aigp_console_api.enterprise import assert_profile_governance
            assert_profile_governance(self._state, draft.manifest)
            assert_control_change_available(self._state, draft.manifest.scope_ref)
            existing = self._state.profiles.get(draft.manifest.ref)
            if existing is not None and existing.digest != draft.manifest.digest:
                raise HTTPException(
                    409,
                    "That Control profile version already exists with different content. Create a new version.",
                )
            previous = self._state.activations.get(draft.manifest.scope_ref)
            event_ref = _ref("control-event")
            activation = ControlActivation(
                version=previous.version + 1 if previous else 0,
                profile_ref=draft.manifest.ref,
                digest=expected_digest,
                activated_by_ref=activated_by_ref,
                authorization_decision_ref=authorization_decision_ref,
                activated_at=utc_now(),
                previous_profile_ref=previous.profile_ref if previous else None,
                evidence_refs=(event_ref,),
            )
            event = ControlEvent(
                event_ref=event_ref,
                scope_ref=draft.manifest.scope_ref,
                profile_ref=draft.manifest.ref,
                action="activated",
                actor_ref=activated_by_ref,
                authorization_decision_ref=authorization_decision_ref,
                observed_at=activation.activated_at,
                evidence_refs=activation.evidence_refs,
            )
            from aigp_console_api.work import commit_records

            records = (
                fence,
                (
                    "activations",
                    draft.manifest.scope_ref,
                    activation,
                    previous.version if previous else None,
                ),
                (
                    "drafts",
                    draft_ref,
                    draft.model_copy(update={"state": "activated"}),
                    draft.revision,
                ),
                ("control_events", event.event_ref, event, None),
            )
            if existing is None:
                records = (("profiles", draft.manifest.ref, draft.manifest, None), *records)
            records = (*records, *self._bundle_records(
                draft.manifest, activation, catalog, rules, expected_head_version, reason))
            commit_records(self._state, records)
            return activation

    def rollback(
        self,
        profile_ref: str,
        *,
        scope_ref: str,
        activated_by_ref: str,
        authorization_decision_ref: str,
    ) -> ControlActivation:
        """Activate an earlier profile of the scope again."""
        target = self._state.profiles.get(profile_ref)
        if target is None or target.scope_ref != scope_ref:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "rollback profile not found")
        from aigp_console_api.enterprise import assert_profile_governance
        assert_profile_governance(self._state, target)
        current = self._state.activations.get(scope_ref)
        if current is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "scope has no active profile")
        event_ref = _ref("control-event")
        activation = ControlActivation(
            version=current.version + 1,
            profile_ref=target.ref,
            digest=target.digest,
            activated_by_ref=activated_by_ref,
            authorization_decision_ref=authorization_decision_ref,
            activated_at=utc_now(),
            previous_profile_ref=current.profile_ref,
            evidence_refs=(event_ref,),
        )
        with self._state.lock:
            from aigp_console_api.enterprise import (
                assert_control_change_available,
                governance_fence_record,
            )
            fence = governance_fence_record(self._state, scope_ref)
            from aigp_console_api.enterprise import assert_profile_governance
            assert_profile_governance(self._state, target)
            assert_control_change_available(self._state, scope_ref)
            event = ControlEvent(
                event_ref=event_ref,
                scope_ref=scope_ref,
                profile_ref=target.ref,
                action="rolled_back",
                actor_ref=activated_by_ref,
                authorization_decision_ref=authorization_decision_ref,
                observed_at=activation.activated_at,
                evidence_refs=activation.evidence_refs,
            )
            from aigp_console_api.work import commit_records

            commit_records(
                self._state,
                (
                    fence,
                    ("activations", scope_ref, activation, current.version),
                    ("control_events", event.event_ref, event, None),
                    *self._bundle_records(target, activation),
                ),
            )
        return activation

    def _assert_acyclic(
        self,
        manifest: ControlProfileManifest,
        *,
        path: tuple[str, ...],
    ) -> None:
        if manifest.ref in path:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "profile inheritance cycle")
        by_ref = {
            **self._state.profiles,
            **{item.manifest.ref: item.manifest for item in self._state.drafts.values()},
        }
        for parent_ref in manifest.parent_profile_refs:
            parent = by_ref.get(parent_ref)
            if parent is None:
                raise HTTPException(422, "Control parent profile is not available.")
            self._assert_acyclic(parent, path=path + (manifest.ref,))


class BuildService:
    """System manifests, validation, local tests and CI submission."""
    def __init__(
        self,
        state: ConsoleState,
        *,
        dispatcher: WorkRequestDispatcher | None = None,
    ) -> None:
        self._state = state
        self._dispatcher = dispatcher

    def save(self, manifest: AgenticSystemManifest) -> AgenticSystemManifest:
        """Store the system manifest."""
        with self._state.lock:
            self._state.systems[manifest.system_ref] = manifest
        return manifest

    def validate(self, system_ref: str) -> SystemValidation:
        """Validate the system against its activated controls."""
        manifest = self._require(system_ref)
        findings: list[ValidationFinding] = []
        activation = self._state.activations.get(manifest.application_ref)
        if activation is None:
            activation = next(
                (
                    item
                    for scope, item in self._state.activations.items()
                    if scope in {manifest.application_ref, manifest.environment}
                ),
                None,
            )
        if activation is None:
            findings.append(
                ValidationFinding(
                    severity="error",
                    code="CONTROL_NOT_ACTIVE",
                    message="No active Control profile covers this system",
                )
            )
        elif (
            activation.profile_ref != manifest.control_profile_ref
            or activation.digest != manifest.control_profile_digest
        ):
            findings.append(
                ValidationFinding(
                    severity="error",
                    code="CONTROL_BINDING_STALE",
                    message="System is not bound to the active Control profile digest",
                )
            )
        findings.extend(self._cycle_findings(manifest))
        profile = self._state.profiles.get(manifest.control_profile_ref)
        if profile:
            from aigp_console_api.enterprise import profile_governance_findings
            findings.extend(ValidationFinding(
                severity="error", code="UNIVERSAL_CONTROL_REQUIRED",
                message="The application profile does not preserve a universal enterprise control.",
                location=field,
            ) for field in profile_governance_findings(self._state, profile, application_ref=manifest.application_ref))
        return SystemValidation(
            system_ref=system_ref,
            digest=manifest.digest,
            valid=not any(item.severity == "error" for item in findings),
            findings=tuple(findings),
            evidence_refs=(),
        )

    def test(self, system_ref: str, *, requested_by_ref: str) -> ConsoleJob:
        """Run the local composition validation as a job."""
        validation = self.validate(system_ref)
        state = JobState.SUCCEEDED if validation.valid else JobState.FAILED
        now = utc_now()
        journey_ref = _ref("journey")
        evidence = self._validation_evidence(validation, journey_ref, now)
        job = ConsoleJob(
            job_ref=_ref("job"),
            kind="build-validation",
            state=state,
            requested_by_ref=requested_by_ref,
            scope_ref=self._require(system_ref).application_ref,
            journey_ref=journey_ref,
            created_at=now,
            updated_at=now,
            progress=100,
            terminal_outcome="validation-passed" if validation.valid else "validation-failed",
            evidence_refs=(evidence.evidence_ref,),
        )
        from aigp_console_api.work import commit_records

        event = ConsoleEvent(
            sequence=1,
            job_ref=job.job_ref,
            event_type=f"job.{state.value}",
            observed_at=now,
            message="Composition validation completed; workload tests run in adopter CI.",
            evidence_ref=evidence.evidence_ref,
        )
        commit_records(
            self._state,
            (
                ("jobs", job.job_ref, job, None),
                ("job_events", job.job_ref, [event], None),
                ("evidence", evidence.evidence_ref, evidence, None),
            ),
        )
        return job

    @staticmethod
    def _validation_evidence(validation, journey_ref, observed_at):
        return EvidenceProjection(
            evidence_ref=_ref("evidence:composition-validation"),
            journey_ref=journey_ref,
            category="Composition validation",
            outcome="passed" if validation.valid else "failed",
            producer="console-composition-validator",
            observed_at=observed_at,
            attributes=validation.model_dump(mode="json"),
        )

    def submit_ci(
        self,
        system_ref: str,
        *,
        requested_by_ref: str,
        source_revision: str,
        idempotency_key: str,
    ) -> tuple[ConsoleJob, ReleaseCandidate | None]:
        """Submit the system to CI, idempotently."""
        manifest = self._require(system_ref)
        control_profile = self._state.profiles.get(manifest.control_profile_ref)
        if control_profile is None or not control_profile.ci_profile_ref:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "active Control profile does not bind a CI profile",
            )
        ci_profile_ref = control_profile.ci_profile_ref
        from aigp_console_api.operations import ci_setup_detail
        setup_detail = ci_setup_detail(self._state, manifest)
        from aigp_console_api.marketplace import ci_detail as marketplace_ci_detail

        setup_detail.update(marketplace_ci_detail(self._state, manifest, source_revision))
        if setup_detail and self._dispatcher is None:
            raise HTTPException(503, "Configured delivery gates require an adopter CI worker; local composition validation cannot certify them.")
        request_digest = _digest(
            {
                "system_ref": system_ref,
                "source_revision": source_revision,
                "ci_profile_ref": ci_profile_ref,
                "requested_by_ref": requested_by_ref,
                **setup_detail,
            }
        )
        existing = self._idempotent_result(
            idempotency_key,
            operation="build.submit_ci",
            request_digest=request_digest,
        )
        if existing is not None:
            stored_job, stored_candidate = existing
            if stored_job.state is JobState.QUEUED and not stored_job.provider_request_ref:
                self._dispatch_ci(stored_job, manifest, source_revision, ci_profile_ref)
                return self._state.jobs[stored_job.job_ref], stored_candidate
            return existing
        validation = self.validate(system_ref)
        now = utc_now()
        candidate = None
        state = JobState.FAILED
        outcome = "failed"
        if validation.valid:
            if self._dispatcher is None:
                candidate = self._produce_local_candidate(
                    manifest,
                    source_revision=source_revision,
                    ci_profile_ref=ci_profile_ref,
                    control_profile=control_profile,
                    created_at=now,
                )
                state = JobState.SUCCEEDED
                outcome = candidate.state  # certified (composition only) or submitted (evidence to review)
            else:
                state = JobState.QUEUED
                outcome = "submitted"
        job_ref = _ref("job")
        journey_ref = _ref("journey")
        evidence = self._validation_evidence(validation, journey_ref, now)
        if candidate is not None:
            candidate = candidate.model_copy(update={"evidence_refs": (evidence.evidence_ref,)})
        provider_request_ref = None
        job = ConsoleJob(
            job_ref=job_ref,
            kind="ci",
            state=state,
            requested_by_ref=requested_by_ref,
            scope_ref=self._require(system_ref).application_ref,
            journey_ref=journey_ref,
            created_at=now,
            updated_at=now,
            progress=100 if state is not JobState.QUEUED else 0,
            terminal_outcome=outcome if state is not JobState.QUEUED else None,
            evidence_refs=(evidence.evidence_ref,),
            provider_request_ref=provider_request_ref,
        )
        from aigp_console_api.work import command_record, commit_records

        idempotency = IdempotencyRecord(
            idempotency_key=idempotency_key,
            operation="build.submit_ci",
            request_digest=request_digest,
            result_ref=job.job_ref,
            secondary_ref=candidate.candidate_ref if candidate else None,
            created_at=now,
        )
        event = ConsoleEvent(
            sequence=1,
            job_ref=job.job_ref,
            event_type=f"job.{job.state.value}",
            observed_at=now,
            message="CI certification queued"
            if state is JobState.QUEUED
            else "CI certification completed",
        )
        records = (
            self._governance_fence(manifest.application_ref),
            ("jobs", job.job_ref, job, None),
            ("job_events", job.job_ref, [event], None),
            ("idempotency", idempotency_key, idempotency, None),
            command_record(
                job,
                "aigp.console.ci.requested",
                {**self._ci_detail(job, manifest, source_revision, ci_profile_ref),
                 "governance_digest": self._governance_digest(manifest.application_ref),
                 "system_manifest": manifest.model_dump(mode="json"), **setup_detail},
            ),
            ("evidence", evidence.evidence_ref, evidence, None),
        )
        if setup_detail.get("build_setup_digest"):
            setup = self._state.build_setups[manifest.system_ref]
            records = (*records, ("build_setups", manifest.system_ref, setup, setup.version))
        if candidate is not None:
            records = (*records, ("candidates", candidate.candidate_ref, candidate, None))
        commit_records(self._state, records)
        if state is JobState.QUEUED:
            self._dispatch_ci(job, manifest, source_revision, ci_profile_ref)
            job = self._state.jobs[job_ref]
        return job, candidate

    def _governance_digest(self, application_ref):
        from aigp_console_api.enterprise import governance
        return governance(self._state, application_ref).digest

    def _governance_fence(self, application_ref):
        from aigp_console_api.enterprise import governance_fence_record
        return governance_fence_record(self._state, application_ref)

    @staticmethod
    def _ci_detail(job, manifest, source_revision, ci_profile_ref):
        return {
            "job_ref": job.job_ref,
            "journey_ref": job.journey_ref,
            "system_ref": manifest.system_ref,
            "system_digest": manifest.digest,
            "control_profile_ref": manifest.control_profile_ref,
            "control_profile_digest": manifest.control_profile_digest,
            "source_revision": source_revision,
            "ci_profile_ref": ci_profile_ref,
            "requested_by_ref": job.requested_by_ref,
        }

    def _dispatch_ci(self, job, manifest, source_revision, ci_profile_ref):
        try:
            provider_request_ref = self._dispatcher.dispatch(
                operation="aigp.console.ci.requested",
                detail=self._state.worker_documents["command:" + job.job_ref].attributes["detail"],
            )
            from aigp_console_api.work import replace_version

            latest = self._state.jobs[job.job_ref]
            updated = latest.model_copy(update={"provider_request_ref": provider_request_ref})
            try:
                replace_version(self._state.jobs, job.job_ref, updated, latest.version)
            except HTTPException as error:
                if error.status_code != 409:
                    raise
        except Exception as error:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "CI dispatch could not be confirmed; retry with the same idempotency key.",
            ) from error

    def _idempotent_result(
        self,
        key: str,
        *,
        operation: str,
        request_digest: str,
    ) -> tuple[ConsoleJob, ReleaseCandidate | None] | None:
        record = self._state.idempotency.get(key)
        if record is None:
            return None
        if record.operation != operation or record.request_digest != request_digest:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "idempotency key was already used for a different request",
            )
        job = self._state.jobs.get(record.result_ref)
        if job is None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "idempotency result is no longer available",
            )
        candidate = (
            self._state.candidates.get(record.secondary_ref) if record.secondary_ref else None
        )
        return job, candidate

    @staticmethod
    def _produce_local_candidate(
        manifest: AgenticSystemManifest,
        *,
        source_revision: str,
        ci_profile_ref: str,
        control_profile: ControlProfileManifest,
        created_at: datetime,
    ) -> ReleaseCandidate:
        """Record an unsigned local candidate; never claim an evaluation that did not run.

        The local Console runs no evaluations. With evaluations required (Control's or the Builder's) the candidate is
        ``submitted``, not certified: Build submits their evidence with the release and the Controller reviews each
        item (T7.9, decision 12 row 7: no hard refusal; a missing one shows red with EVIDENCE_MISSING)."""

        required = tuple(dict.fromkeys((*control_profile.evaluation_profile_refs, *manifest.evaluation_profile_refs)))
        return ReleaseCandidate(
            candidate_ref=f"candidate-{uuid4()}",
            release_id=_ref("release"),
            system_ref=manifest.system_ref,
            system_digest=manifest.digest,
            control_profile_ref=manifest.control_profile_ref,
            control_profile_digest=manifest.control_profile_digest,
            source_revision=source_revision,
            signature_ref="signature:local-development:unsigned",
            ci_profile_ref=ci_profile_ref,
            state="submitted" if required else "certified",
            evidence_refs=(),
            created_at=created_at,
        )

    def _require(self, system_ref: str) -> AgenticSystemManifest:
        manifest = self._state.systems.get(system_ref)
        if manifest is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "system manifest not found")
        return manifest

    @staticmethod
    def _cycle_findings(manifest: AgenticSystemManifest) -> list[ValidationFinding]:
        graph: dict[str, list[str]] = {}
        for edge in manifest.edges:
            # Bounds belong to an edge, not to every parallel edge between its
            # endpoints. Every cycle in the remaining graph must be rejected.
            if edge.max_iterations is None:
                graph.setdefault(edge.source_ref, []).append(edge.target_ref)
        visiting: set[str] = set()
        visited: set[str] = set()
        findings: list[ValidationFinding] = []
        for root in graph:
            if root in visited:
                continue
            visiting.add(root)
            stack = [(root, iter(graph.get(root, [])))]
            while stack:
                node, targets = stack[-1]
                target = next(targets, None)
                if target is None:
                    stack.pop()
                    visiting.remove(node)
                    visited.add(node)
                elif target in visiting:
                    findings.append(
                        ValidationFinding(
                            severity="error",
                            code="UNBOUNDED_CYCLE",
                            message=f"Unbounded cycle reaches {target}",
                            location=target,
                        )
                    )
                elif target not in visited:
                    visiting.add(target)
                    stack.append((target, iter(graph.get(target, []))))
        return findings

class ExecuteService:
    """Promotions, operational summaries and availability overrides."""
    def __init__(
        self,
        state: ConsoleState,
        *,
        dispatcher: WorkRequestDispatcher | None = None,
    ) -> None:
        self._state = state
        self._dispatcher = dispatcher

    def promote(
        self,
        candidate_ref: str,
        *,
        environment: str,
        requested_by_ref: str,
        idempotency_key: str,
    ) -> PromotionProjection:
        """Promote a candidate to an environment, idempotently."""
        request_digest = _digest(
            {
                "candidate_ref": candidate_ref,
                "environment": environment,
                "requested_by_ref": requested_by_ref,
            }
        )
        existing = self._state.idempotency.get(idempotency_key)
        if existing is not None:
            if existing.operation != "execute.promote" or existing.request_digest != request_digest:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "idempotency key was already used for a different request",
                )
            projection = self._state.promotions.get(existing.result_ref)
            if projection is None:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "idempotency result is no longer available",
                )
            return projection
        candidate = self._state.candidates.get(candidate_ref)
        if candidate is None or candidate.state != "certified":
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "candidate is not certified")
        from aigp_console_api.enterprise import assert_candidate_governance
        assert_candidate_governance(self._state, candidate_ref)
        transitions = self._local_promotion_states()
        promotion_ref = _ref("promotion")
        journey_ref = _ref("journey")
        provider_request_ref = None
        if self._dispatcher is not None:
            transitions = (PromotionState.REQUESTED,)
            try:
                provider_request_ref = self._dispatcher.dispatch(
                    operation="aigp.console.promotion.requested",
                    detail={
                        "promotion_ref": promotion_ref,
                        "journey_ref": journey_ref,
                        "candidate_ref": candidate_ref,
                        "release_id": candidate.release_id,
                        "system_digest": candidate.system_digest,
                        "control_profile_ref": candidate.control_profile_ref,
                        "control_profile_digest": candidate.control_profile_digest,
                        "environment": environment,
                        "requested_by_ref": requested_by_ref,
                    },
                )
            except Exception as error:
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    "promotion request dispatch failed",
                ) from error
        projection = PromotionProjection(
            promotion_ref=promotion_ref,
            candidate_ref=candidate_ref,
            environment=environment,
            state=transitions[-1].value,
            states=tuple(item.value for item in transitions),
            requested_by_ref=requested_by_ref,
            journey_ref=journey_ref,
            evidence_refs=candidate.evidence_refs + (_ref("evidence:promotion"),),
            updated_at=utc_now(),
            provider_request_ref=provider_request_ref,
        )
        with self._state.lock:
            self._state.promotions[projection.promotion_ref] = projection
            self._state.idempotency[idempotency_key] = IdempotencyRecord(
                idempotency_key=idempotency_key,
                operation="execute.promote",
                request_digest=request_digest,
                result_ref=projection.promotion_ref,
                created_at=projection.updated_at,
            )
        return projection

    @staticmethod
    def _local_promotion_states() -> tuple[PromotionState, ...]:
        """Mirror the governed coordinator timeline only for the local fake adapter."""

        return (
            PromotionState.REQUESTED,
            PromotionState.RELEASE_VERIFIED,
            PromotionState.AUTHORIZED,
            PromotionState.PRE_DEPLOY_GATES_PASSED,
            PromotionState.ROLLBACK_POINT_CAPTURED,
            PromotionState.CANDIDATE_DEPLOYED,
            PromotionState.POST_DEPLOY_GATES_PASSED,
            PromotionState.PRE_PROMOTION_GATES_PASSED,
            PromotionState.CANDIDATE_PROMOTED,
            PromotionState.OBSERVING,
            PromotionState.FINALIZING,
            PromotionState.SUCCEEDED,
        )

    def summary(self, scope_ref: str) -> OperationalSummary:
        """The scope's operational summary."""
        active_overrides = sum(
            1
            for item in self._state.overrides.values()
            if item.routing_scope == scope_ref and item.expires_at > datetime.now(UTC)
        )
        return OperationalSummary(
            scope_ref=scope_ref,
            observed_at=utc_now(),
            freshness_seconds=0,
            active_journeys=0,
            success_rate=None,
            error_rate=None,
            latency_p95_ms=None,
            policy_denials=0,
            guardrail_interventions=0,
            open_resilience_overrides=active_overrides,
            pending_reviews=sum(
                1
                for review in self._state.reviews.values()
                if review.scope_ref == scope_ref and review.state not in {"approved", "rejected"}
            ),
            health_status="unknown",
            release_ref=next(
                (
                    item.candidate_ref
                    for item in reversed(tuple(self._state.promotions.values()))
                    if item.environment == scope_ref
                    and item.state == PromotionState.SUCCEEDED.value
                ),
                None,
            ),
        )

    def put_override(
        self,
        *,
        target_ref: str,
        routing_scope: str,
        action: AvailabilityAction,
        reason_code: str,
        expires_at: datetime,
        expected_version: int | None,
        requested_by_ref: str,
        authorization_decision_ref: str,
        idempotency_key: str,
        budget_limit_usd: Decimal | None = None,
    ) -> TargetAvailabilityOverride:
        """Record an availability override (CAS, idempotent)."""
        from aigp_console_api.work import commit_records

        request_digest = _digest(
            {
                "target": target_ref,
                "scope": routing_scope,
                "action": action.value,
                "reason": reason_code,
                "expires_at": expires_at.isoformat(),
                "expected_version": expected_version,
                "actor": requested_by_ref,
                **({"budget_limit_usd": str(budget_limit_usd)} if budget_limit_usd is not None else {}),
            }
        )
        record = self._state.idempotency.get(idempotency_key)
        if record is not None:
            if record.operation != "execute.override" or record.request_digest != request_digest:
                raise HTTPException(409, "Idempotency key belongs to another request.")
            return TargetAvailabilityOverride.model_validate(
                self._state.worker_documents[record.result_ref].attributes
            )
        existing = next(
            (
                item
                for item in self._state.overrides.values()
                if item.target_ref == target_ref and item.routing_scope == routing_scope
            ),
            None,
        )
        if existing is not None and existing.version != expected_version:
            raise HTTPException(status.HTTP_409_CONFLICT, "resilience override version conflict")
        if existing is None and expected_version is not None:
            raise HTTPException(409, "Resilience override does not exist at the expected version.")
        version = 1 if existing is None else existing.version + 1
        now = utc_now()
        try:
            override = TargetAvailabilityOverride(
                override_ref=existing.override_ref
                if existing
                else "override:" + _digest({"target": target_ref, "scope": routing_scope}),
                target_ref=target_ref,
                routing_scope=routing_scope,
                action=action,
                reason_code=reason_code,
                expires_at=expires_at,
                version=version,
                requested_by_ref=requested_by_ref,
                authorization_decision_ref=authorization_decision_ref,
                created_at=now,
                budget_limit_usd=budget_limit_usd,
            )
        except (ValidationError, TypeError) as error:
            raise HTTPException(
                422, "Override expiry must be timezone-aware and in the future, and a budget cap names a limit "
                "within the budget bounds."
            ) from error
        result_ref = "override-result:" + hashlib.sha256(idempotency_key.encode()).hexdigest()
        commit_records(
            self._state,
            (
                (
                    "overrides",
                    override.override_ref,
                    override,
                    existing.version if existing else None,
                ),
                (
                    "worker_documents",
                    result_ref,
                    WorkerDocument(
                        document_ref=result_ref, attributes=override.model_dump(mode="json")
                    ),
                    None,
                ),
                (
                    "idempotency",
                    idempotency_key,
                    IdempotencyRecord(
                        idempotency_key=idempotency_key,
                        operation="execute.override",
                        request_digest=request_digest,
                        result_ref=result_ref,
                        created_at=now,
                    ),
                    None,
                ),
            ),
        )
        return override


__all__ = ["BuildService", "ControlService", "ExecuteService"]
