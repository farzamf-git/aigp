"""Release qualification and the registry lifecycle (plan WP CTL-4, gaps 28 and 31).

Build submits a signed, certified candidate with its kit digest, conformance
report digest and the AWS Agent Registry records it created and submitted at
hook-up request (use_case_kit.py). Control approves the evidence first, then the
candidate; the candidate approval is the registry approval: the Control approver
moves each Build-submitted record to APPROVED (the registry owns "approved",
value-owners.yaml registry-approval; this record keeps the evidence). The Console
role may not create or submit records, so the approver is never the submitter.
Each change writes the release record and its outbox event in one
``commit_records`` transaction (L1); consumers re-read the record, so an event
that arrives out of order never deploys a release that moved on. The approver
is never the submitter (T6), and an approval fails with 409 when the Control
bundle head moved since the submission (CB5).

Evidence (T7.9, decision 12 rows 2, 7, 8): Control defines the required items in advance (the hub catalog's
``ci_cd.required_evidence``, the evaluations the Control profile and the system require, and the CI signature).
Build submits the evidence with the release; ``classify_evidence`` shows each item green, yellow or red, and
nothing refuses on its own. The Controller sends the release back (``reject`` on pending evidence: the release
stays open with the reason and Build submits again) or accepts it (``approve_evidence`` stores the colours seen),
then approves the candidate and its records as before.

A release is not required to approve artifacts: ``decide_records`` lets the Control
approver approve or reject the records Build submitted for one kit digest directly
(np has no CI worker, so no certified candidate exists). The checks are the same
ones the release path runs (``AgentRegistryReleases.decide``), and the registry
record status stays the one owner of "approved".
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, Literal, Protocol
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field

from agentic_harness.core.clock import Clock, SystemClock
from agentic_harness.core.control_catalog import EvidenceRequirement
from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness_delivery.ci import EVIDENCE_MISSING
from agentic_harness_delivery.deployment.hookup_kit import RegistryRecordRef
from aigp_console_api.demo_mode import separation_of_duties_waiver

Stage = Literal["draft", "candidate", "approved", "deployed", "deprecated", "retired"]
_DIGEST = Field(pattern=r"^sha256:[0-9a-f]{64}$")
_REF = Field(min_length=1, max_length=512)
UNSIGNED = "signature:local-development:unsigned"
# Moves after approval; the native record follows to DEPRECATED (it has no retired status).
LATER_STAGES: dict[str, frozenset[str]] = {
    "approved": frozenset({"deployed", "deprecated", "retired"}),
    "deployed": frozenset({"deprecated", "retired"}),
    "deprecated": frozenset({"retired"}),
}


Colour = Literal["green", "yellow", "red"]
SIGNATURE_ITEM = "ci:signature"  # the Console's own item: an adopter-signed certified candidate (GenericCertifier)


class SubmittedEvidence(ImmutableSchema):
    """One item of evidence Build submits: its outcome, when it was produced and where it is."""

    outcome: Literal["passed", "partial", "failed"]
    observed_at: datetime
    evidence_ref: str | None = Field(default=None, max_length=1024)  # a digest, report URI or job ref
    detail: str | None = Field(default=None, max_length=1024)


class EvidenceItem(ImmutableSchema):
    """One required item as the Controller sees it; advisory, the Controller decides."""

    item_ref: str = _REF
    kind: str = Field(min_length=1, max_length=32)
    colour: Colour
    cause: str = Field(max_length=2048)
    meaning: str = Field(max_length=512)  # what Control said this colour means for the item
    evidence: SubmittedEvidence | None = None


def required_evidence(catalog, control_profile, system) -> tuple[EvidenceRequirement, ...]:
    """What Control requires of a release: the hub catalog's items, then each evaluation the Control profile or the
    system names (an evaluation item unless the catalog lists it), then the CI signature."""
    listed = tuple(catalog.ci_cd.required_evidence) if catalog is not None and catalog.ci_cd else ()
    known = {item.item_ref for item in listed}
    evaluations = dict.fromkeys((*getattr(control_profile, "evaluation_profile_refs", ()),
                                 *getattr(system, "evaluation_profile_refs", ())))
    derived = tuple(EvidenceRequirement(item_ref=ref, kind="evaluation", green="The evaluation ran and passed.",
                                        yellow="The evaluation ran with a partial or stale result.",
                                        red="The evaluation did not run or failed.")
                    for ref in evaluations if ref not in known)
    signature = EvidenceRequirement(item_ref=SIGNATURE_ITEM, kind="ci_gate",
                                    green="An adopter CI worker certified and signed the candidate.",
                                    yellow="Not used.", red="No CI worker certified the candidate.")
    return (*listed, *derived, signature)


def classify_evidence(required, submitted: Mapping[str, Any], candidate, now: datetime) -> tuple[EvidenceItem, ...]:
    """Each required item green (present and passed), yellow (present, partial or stale) or red (missing, failed or
    unreadable, with the cause). The signature item is the Console's: Build cannot submit it."""
    items = []
    for need in required:
        def item(colour, cause, evidence=None, need=need):
            return EvidenceItem(item_ref=need.item_ref, kind=need.kind, colour=colour, cause=cause,
                                meaning=getattr(need, colour), evidence=evidence)
        if need.item_ref == SIGNATURE_ITEM:
            signed = candidate.state == "certified" and candidate.signature_ref != UNSIGNED
            items.append(item("green", f"signed by {candidate.signature_ref}") if signed else item(
                "red", f"the candidate is {candidate.state} and {candidate.signature_ref}: no CI worker certified it"))
            continue
        raw = submitted.get(need.item_ref)
        if raw is None:
            items.append(item("red", f"{EVIDENCE_MISSING}: Build submitted no evidence for {need.item_ref}"))
            continue
        try:
            evidence = SubmittedEvidence.model_validate(raw)
        except ValueError as error:  # fail closed: evidence that cannot be read is red, never green
            items.append(item("red", f"the evidence cannot be read: {str(error)[:1500]}"))
            continue
        age = now - evidence.observed_at
        if evidence.outcome == "failed":
            items.append(item("red", evidence.detail or "the evidence reports a failure", evidence))
        elif evidence.outcome == "partial":
            items.append(item("yellow", evidence.detail or "the evidence is partial", evidence))
        elif need.max_age_hours is not None and age > timedelta(hours=need.max_age_hours):
            items.append(item("yellow", f"produced {age} ago, older than {need.max_age_hours} h", evidence))
        else:
            items.append(item("green", evidence.detail or "present and passed", evidence))
    return tuple(items)


class ReleaseSubmission(ImmutableSchema):
    """What Build supplies: the candidate, its kit digest and its conformance report digest."""

    candidate_ref: str = _REF
    kit_digest: str = _DIGEST
    conformance_report_digest: str = _DIGEST
    control_scope_ref: str = _REF
    # The CD stage whose registry holds the records (the first stage: hook-up request), and the records themselves in
    # the hook-up input shape (hookup_kit.REGISTRY_RECORD_IDS: artifact ref -> RegistryRecordRef).
    stage: str = Field(min_length=1, max_length=64)
    registry_record_ids: dict[str, RegistryRecordRef] = Field(min_length=1, max_length=32)
    # T7.9: item_ref -> the evidence (SubmittedEvidence's shape); kept raw so an unreadable item shows red.
    evidence: dict[str, dict[str, Any]] = Field(default_factory=dict, max_length=64)


class StageRecordsApproval(ImmutableSchema):
    """A promoted stage's copies (aigp promote): the same artifacts, now submitted in that stage's registry."""

    expected_version: int = Field(ge=0)
    registry_record_ids: dict[str, RegistryRecordRef] = Field(min_length=1, max_length=32)


class RecordsDecision(ImmutableSchema):
    """Control's direct decision on the records Build submitted for one kit digest (no release needed)."""

    control_scope_ref: str = _REF
    stage: str = Field(min_length=1, max_length=64)
    kit_digest: str = _DIGEST
    registry_record_ids: dict[str, RegistryRecordRef] = Field(min_length=1, max_length=32)
    reason: str = Field(min_length=1, max_length=200)


# A registry decision on a stage's records.
class RecordsDecisionView(ImmutableSchema):
    stage: str
    kit_digest: str
    status: Literal["APPROVED", "REJECTED"]
    decided_by_ref: str
    record_ids: list[str]


# A release under qualification and its stage.
class ReleaseRecord(ImmutableSchema):
    release_ref: str = _REF
    candidate_ref: str = _REF
    application_ref: str = _REF
    control_scope_ref: str = _REF
    bundle_version: int = Field(ge=1)
    bundle_digest: str = _DIGEST
    kit_digest: str = _DIGEST
    conformance_report_digest: str = _DIGEST
    signature_ref: str = _REF
    stage: Stage = "candidate"
    evidence: Literal["pending", "approved", "rejected"] = "pending"
    submitted_by_ref: str = _REF
    evidence_approved_by_ref: str | None = None
    approved_by_ref: str | None = None
    # CD stage -> the records approved there (evidence; the registry owns "approved", value-owners registry-approval).
    registry_records: dict[str, dict[str, RegistryRecordRef]] = Field(default_factory=dict)
    reason: str | None = Field(default=None, max_length=1024)
    evidence_items: tuple[EvidenceItem, ...] = ()  # T7.9: the required items and their colours at submission
    accepted_colours: dict[str, Colour] = Field(default_factory=dict)  # what the Controller saw when accepting
    # "off (demo)": hardening.toml turned separation of duties off and the submitter approved (owner 2026-12-12).
    separation_of_duties: str | None = Field(default=None, max_length=64)
    version: int = Field(default=0, ge=0)
    updated_at: datetime


class ReleaseEvent(ImmutableSchema):
    """Outbox entry written with the record; a consumer re-reads the record before acting."""

    event_ref: str = _REF
    release_ref: str = _REF
    stage: Stage
    evidence: Literal["pending", "approved", "rejected"]
    record_version: int = Field(ge=0)
    actor_ref: str = _REF
    observed_at: datetime


class RegistryApprovalRefused(RuntimeError):
    """A Build-submitted record is not the release's (another artifact digest) or not awaiting approval."""


class NativeReleaseRegistry(Protocol):
    """The Agent Registry calls release qualification needs."""
    def approve(self, record: ReleaseRecord, stage: str, records: dict[str, RegistryRecordRef], *,
                approver: str) -> None:
        """Approve Build-submitted records in that stage's registry (RegistryApprovalRefused when one is not the
        release's, or the stage has no registry)."""

    def deprecate(self, records: dict[str, dict[str, RegistryRecordRef]], *, reason: str) -> None:
        """Move the records of every stage to DEPRECATED."""

    def decide(self, stage: str, kit_digest: str, records: dict[str, RegistryRecordRef], *, status: str,
               reason: str) -> None:
        """Move Build-submitted records of ``kit_digest`` to ``status`` (APPROVED or REJECTED) in that stage's
        registry (RegistryApprovalRefused when one is not the kit's, not pending, or the stage has no registry)."""


def release_key(candidate_ref: str) -> str:
    """The state key of a candidate's release."""
    return f"release:{candidate_ref}"


class QualificationService:
    """Submits, approves and moves releases."""
    def __init__(self, state, *, registry: NativeReleaseRegistry | None, catalog=lambda scope_ref: None,
                 clock: Clock | None = None) -> None:
        # ``catalog``: the scope's verified hub catalog (build_review.catalog_from_head) or None; it raises when the
        # head's catalog fails verification, so a submission never runs on unknown requirements.
        self._state, self._registry, self._catalog = state, registry, catalog
        self._clock = clock or SystemClock()

    def _commit(self, record: ReleaseRecord, expected: int | None, actor: str) -> ReleaseRecord:
        from aigp_console_api.work import commit_records

        event = ReleaseEvent(event_ref=f"release-event:{uuid4()}", release_ref=record.release_ref,
                             stage=record.stage, evidence=record.evidence, record_version=record.version,
                             actor_ref=actor, observed_at=record.updated_at)
        commit_records(self._state, (
            ("release_records", record.release_ref, record, expected),
            ("release_outbox", event.event_ref, event, None),
        ))
        return record

    def submit(self, submission: ReleaseSubmission, actor: str) -> ReleaseRecord:
        """Submit a certified candidate for qualification."""
        candidate = self._state.candidates.get(submission.candidate_ref)
        if candidate is None:
            raise HTTPException(404, "Candidate not found.")
        if candidate.state not in {"certified", "submitted"}:
            raise HTTPException(422, f"A {candidate.state} candidate is not submitted for release.")
        system = (self._state.candidate_systems.get(candidate.candidate_ref)
                  or self._state.systems.get(candidate.system_ref))
        if system is None:
            raise HTTPException(409, "Candidate composition snapshot is unavailable. Recertify.")
        head = self._state.control_bundle_heads.get(submission.control_scope_ref)
        if head is None:
            raise HTTPException(422, "The Control scope has no published bundle to qualify against.")
        required = required_evidence(self._catalog(submission.control_scope_ref),
                                     self._state.profiles.get(candidate.control_profile_ref), system)
        unknown = sorted(set(submission.evidence) - {item.item_ref for item in required} | (
            {SIGNATURE_ITEM} & set(submission.evidence)))
        if unknown:
            raise HTTPException(422, f"Control requires no evidence named {unknown} (the signature is the Console's).")
        now = self._clock.now()
        items = classify_evidence(required, submission.evidence, candidate, now)
        current = self._state.release_records.get(release_key(candidate.candidate_ref))
        if current is not None and (current.stage, current.evidence) != ("candidate", "rejected"):
            raise HTTPException(409, f"The release is {current.stage} with {current.evidence} evidence; "
                                     "Build submits again only after the Controller sends it back.")
        record = ReleaseRecord(
            release_ref=release_key(candidate.candidate_ref), candidate_ref=candidate.candidate_ref,
            application_ref=system.application_ref, control_scope_ref=submission.control_scope_ref,
            bundle_version=head.version, bundle_digest=head.bundle_digest, kit_digest=submission.kit_digest,
            conformance_report_digest=submission.conformance_report_digest,
            signature_ref=candidate.signature_ref,
            registry_records={submission.stage: submission.registry_record_ids},
            submitted_by_ref=actor, evidence_items=items, version=current.version + 1 if current else 0,
            updated_at=now)
        return self._commit(record, current.version if current else None, actor)

    def _current(self, release_ref: str, expected_version: int) -> ReleaseRecord:
        record = self._state.release_records.get(release_ref)
        if record is None:
            raise HTTPException(404, "Release not found.")
        if record.version != expected_version:
            raise HTTPException(409, "Release changed. Reload its current version.")
        return record

    def _review(self, release_ref: str, expected_version: int, actor: str) -> ReleaseRecord:
        record = self._current(release_ref, expected_version)
        if record.stage != "candidate":
            raise HTTPException(409, f"The release is {record.stage}; only a candidate is reviewed.")
        waiver = separation_of_duties_waiver(actor == record.submitted_by_ref, HTTPException(
            403, "The submitter cannot approve or reject its own release."))
        if waiver:
            record = record.model_copy(update={"separation_of_duties": waiver})
        head = self._state.control_bundle_heads.get(record.control_scope_ref)
        if head is None or (head.version, head.bundle_digest) != (record.bundle_version, record.bundle_digest):
            raise HTTPException(409, "The Control bundle head moved. Resubmit against the current bundle.")
        return record

    def _next(self, record: ReleaseRecord, **changes) -> ReleaseRecord:
        return record.model_copy(update={**changes, "version": record.version + 1, "updated_at": self._clock.now()})

    def approve_evidence(self, release_ref: str, expected_version: int, actor: str) -> ReleaseRecord:
        """Approve the release evidence."""
        record = self._review(release_ref, expected_version, actor)
        if record.evidence != "pending":
            raise HTTPException(409, f"The evidence is already {record.evidence}.")
        colours = {item.item_ref: item.colour for item in record.evidence_items}
        return self._commit(self._next(record, evidence="approved", evidence_approved_by_ref=actor,
                                       accepted_colours=colours), record.version, actor)

    def approve(self, release_ref: str, expected_version: int, actor: str) -> ReleaseRecord:
        """Approve the release after its evidence is approved."""
        record = self._review(release_ref, expected_version, actor)
        if record.evidence != "approved":
            raise HTTPException(409, "Approve the release evidence before the candidate.")
        if self._registry is None:
            raise HTTPException(503, "Native AWS Agent Registry approval is not configured.")
        updated = self._next(record, stage="approved", approved_by_ref=actor)
        # A commit that loses the race leaves the records approved; a retry converges on them.
        (stage, records), = record.registry_records.items()  # submit holds exactly the first stage's records
        self._approve_records(updated, stage, records, actor)
        return self._commit(updated, record.version, actor)

    def approve_stage(self, release_ref: str, stage: str, request: StageRecordsApproval,
                      actor: str) -> ReleaseRecord:
        """Approve a promoted stage's copies (aigp promote submitted them in that stage's registry): only for an
        approved release, the same artifacts and versions, by a principal other than the Build submitter."""
        record = self._current(release_ref, request.expected_version)
        if record.stage not in {"approved", "deployed"}:
            raise HTTPException(409, f"The release is {record.stage}; approve the release before a later stage.")
        waiver = separation_of_duties_waiver(actor == record.submitted_by_ref, HTTPException(
            403, "The submitter cannot approve its own release's records."))
        if stage in record.registry_records:
            raise HTTPException(409, f"The release's {stage} records are already approved.")
        first = next(iter(record.registry_records.values()))
        if {name: (ref.name, ref.record_version) for name, ref in request.registry_record_ids.items()} != {
                name: (ref.name, ref.record_version) for name, ref in first.items()}:
            raise HTTPException(409, "The stage records are not the release's artifacts and versions.")
        if self._registry is None:
            raise HTTPException(503, "Native AWS Agent Registry approval is not configured.")
        self._approve_records(record, stage, request.registry_record_ids, actor)
        updated = self._next(record, registry_records={**record.registry_records, stage: request.registry_record_ids},
                             **({"separation_of_duties": waiver} if waiver else {}))
        return self._commit(updated, record.version, actor)

    def _approve_records(self, record: ReleaseRecord, stage: str, records: dict[str, RegistryRecordRef],
                         actor: str) -> None:
        try:
            self._registry.approve(record, stage, records, approver=actor)
        except RegistryApprovalRefused as refused:
            raise HTTPException(409, str(refused)) from None

    def decide_records(self, decision: RecordsDecision, actor: str, *, approve: bool) -> RecordsDecisionView:
        """Approve or reject the records Build submitted for one kit digest, without a release. Two-person: the
        Console role cannot create or submit records (IAM), and the approver may not be a preparer of a hook-up of
        that kit digest (hookup_routes ``prepared_by``)."""
        if self._registry is None:
            raise HTTPException(503, "Native AWS Agent Registry approval is not configured.")
        prepared = {item.attributes.get("prepared_by") for item in self._state.hookups.values()
                    if item.attributes.get("kit_digest") == decision.kit_digest}
        waiver = separation_of_duties_waiver(actor in prepared, HTTPException(
            403, "The preparer of this kit's hook-up cannot approve its registry records."))
        status = "APPROVED" if approve else "REJECTED"
        # The audit is the record's statusReason, so a waived two-person rule is written there.
        note = f" (separation of duties {waiver})" if waiver else ""
        try:
            self._registry.decide(decision.stage, decision.kit_digest, decision.registry_record_ids, status=status,
                                  reason=f"AIGP Control {status.lower()} by {actor}{note}: {decision.reason}")
        except RegistryApprovalRefused as refused:
            raise HTTPException(409, str(refused)) from None
        except Exception as error:  # fail closed: a registry error never reads as decided
            raise HTTPException(502, f"Agent Registry {type(error).__name__}: {error}") from None
        # shortcut: the audit is the record's statusReason plus CloudTrail; add a Console event record if Control needs a list view.
        return RecordsDecisionView(stage=decision.stage, kit_digest=decision.kit_digest, status=status,
                                   decided_by_ref=actor, record_ids=sorted(ref.record_id for ref in
                                                                            decision.registry_record_ids.values()))

    def reject(self, release_ref: str, expected_version: int, actor: str, reason: str) -> ReleaseRecord:
        """Pending evidence: send it back (the release stays a candidate; Build submits again). Accepted evidence:
        reject the candidate (retired)."""
        record = self._review(release_ref, expected_version, actor)
        if record.evidence == "rejected":
            raise HTTPException(409, "The evidence is already sent back; Build submits again.")
        changes = {"evidence": "rejected"} if record.evidence == "pending" else {"stage": "retired"}
        return self._commit(self._next(record, reason=reason, **changes), record.version, actor)

    def move(self, release_ref: str, expected_version: int, actor: str, stage: Stage, reason: str) -> ReleaseRecord:
        """Move the release to a later stage."""
        record = self._current(release_ref, expected_version)
        if stage not in LATER_STAGES.get(record.stage, ()):
            raise HTTPException(409, f"A {record.stage} release cannot move to {stage}.")
        if stage in {"deprecated", "retired"} and record.stage != "deprecated":
            if self._registry is None or not record.registry_records:
                raise HTTPException(503, "Native AWS Agent Registry approval is not configured.")
            self._registry.deprecate(record.registry_records, reason=reason)
        return self._commit(self._next(record, stage=stage, reason=reason), record.version, actor)


def deployable(state, event: ReleaseEvent) -> ReleaseRecord | None:
    """Return the release only if its current record is still the approved one the event names."""
    record = state.release_records.get(event.release_ref)
    if record is None or record.stage != "approved" or record.version != event.record_version:
        return None
    return record


class AgentRegistryReleases:
    """Registry approval on the existing AIGP registry port (``agent-registry-control``): approve, never create.

    ``stage_registries`` is the Console's ``StageRegistryArns`` (one registry per CD stage, mapped by its
    ``aigp:stage`` tag on first use); the approval of a stage changes records in that stage's registry only."""

    def __init__(self, control, *, stage_registries: str) -> None:
        self._control, self._arns, self._stages = control, stage_registries, None

    def _registry_id(self, stage: str) -> str:
        if self._stages is None:
            self._stages = self._control.stage_registries(self._arns)
        if stage not in self._stages:
            raise RegistryApprovalRefused(f"No Agent Registry is tagged aigp:stage={stage}.")
        return self._stages[stage]

    def approve(self, record: ReleaseRecord, stage: str, records: dict[str, RegistryRecordRef], *,
                approver: str) -> None:
        """Approve the stage's records in its registry."""
        self.decide(stage, record.kit_digest, records, status="APPROVED",
                    reason=f"AIGP release {record.release_ref} ({stage}): evidence by "
                           f"{record.evidence_approved_by_ref}, approved by {approver}")

    def decide(self, stage: str, kit_digest: str, records: dict[str, RegistryRecordRef], *, status: str,
               reason: str) -> None:
        """Record a decision on every record after checking each one."""
        registry_id = self._registry_id(stage)
        checked = []
        for name, ref in sorted(records.items()):  # every record is checked before any status changes
            current = self._control.get_record(registry_id, ref.record_id)
            digest = (current.get("customMetadata") or {}).get("artifact_digest")
            if digest != kit_digest:
                raise RegistryApprovalRefused(f"Registry record {ref.record_id} is for {digest}, not {kit_digest}.")
            if (current.get("name"), current.get("recordVersion")) != (ref.name, ref.record_version) or ref.name != name:
                raise RegistryApprovalRefused(f"Registry record {ref.record_id} is not {name} version {ref.record_version}.")
            if current.get("status") == status:
                continue
            if current.get("status") != "PENDING_APPROVAL":
                raise RegistryApprovalRefused(f"Registry record {ref.record_id} is {current.get('status')}; "
                                              "Build submits it for approval first.")
            checked.append(ref.record_id)
        for record_id in checked:
            self._control.update_status(registry_id, record_id, status=status, reason=reason[:255])

    def deprecate(self, records: dict[str, dict[str, RegistryRecordRef]], *, reason: str) -> None:
        """Deprecate every record of every stage."""
        for stage, refs in sorted(records.items()):
            registry_id = self._registry_id(stage)
            for ref in refs.values():
                self._control.update_status(registry_id, ref.record_id, status="DEPRECATED", reason=reason[:255])


def registry_from_environment(environ=None) -> NativeReleaseRegistry | None:
    """No stage registries means no native approval: candidate approval then answers 503 (fail closed)."""
    environ = os.environ if environ is None else environ
    arns = environ.get("AIGP_AGENT_REGISTRY_ARNS")
    if not arns:
        return None
    region = environ.get("AWS_REGION")
    if not region:
        raise RuntimeError("Native Registry approval requires AWS_REGION")
    from agentic_harness.control_plane.registry.providers.aws.control import (
        AgentRegistryControlPlane,
    )

    return AgentRegistryReleases(AgentRegistryControlPlane(region), stage_registries=arns)


__all__ = [
    "AgentRegistryReleases",
    "EvidenceItem",
    "NativeReleaseRegistry",
    "RecordsDecision",
    "RecordsDecisionView",
    "RegistryApprovalRefused",
    "QualificationService",
    "ReleaseEvent",
    "ReleaseRecord",
    "ReleaseSubmission",
    "Stage",
    "StageRecordsApproval",
    "SubmittedEvidence",
    "classify_evidence",
    "deployable",
    "registry_from_environment",
    "release_key",
    "required_evidence",
]
