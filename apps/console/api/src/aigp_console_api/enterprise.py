"""Enterprise Console gates, nomination and truthful deployment projections.

Universal controls bind owner capability references. Their policy execution
remains the responsibility of the registered owner/adopter, not this Console.
"""
from __future__ import annotations

from collections.abc import Mapping
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException

from aigp_console_api.contracts import BuildSetupSnapshot, IdempotencyRecord, JobState, utc_now
from aigp_console_api.enterprise_contracts import (
    ArchiveRecord,
    CandidateAvailability,
    CandidateNomination,
    EnterpriseControls,
    EnterpriseGovernance,
    FleetDeployment,
    GovernanceFence,
    RetentionItem,
    RetentionPreview,
)
from aigp_console_api.services import _digest


def governance(state, application_ref: str) -> EnterpriseGovernance:
    """The application's stored governance, or the default from its activation."""
    stored = state.governance.get(application_ref)
    activation = state.activations.get(application_ref)
    if stored:
        return stored.model_copy(update={
            "active_control_profile_ref": activation.profile_ref if activation else None,
            "active_control_profile_digest": activation.digest if activation else None,
        })
    profile = state.profiles.get(activation.profile_ref) if activation else None
    controls = EnterpriseControls.model_validate({
        key: getattr(profile, key) for key in EnterpriseControls.model_fields
    }) if profile else EnterpriseControls()
    return EnterpriseGovernance(
        application_ref=application_ref, version=0, controls=controls,
        digest=_digest({"application_ref": application_ref, "controls": controls.model_dump(mode="json")}),
        active_control_profile_ref=activation.profile_ref if activation else None,
        active_control_profile_digest=activation.digest if activation else None,
        updated_at=activation.activated_at if activation else utc_now(),
        updated_by_ref=activation.activated_by_ref if activation else "console:unconfigured",
    )


def seed_governance(state):
    """Freeze real adopted baseline once; subsequent activations cannot redefine it."""
    from aigp_console_api.work import put_once
    for scope_ref in state.activations:
        if scope_ref in state.scopes and state.scopes[scope_ref].scope_type == "application":
            put_once(state.governance, scope_ref, governance(state, scope_ref))


def save_governance(state, request, actor):
    """Save the application's governance under its fence."""
    from aigp_console_api.work import commit_records
    current = governance(state, request.application_ref)
    fence = governance_fence_record(state, request.application_ref)
    assert_control_change_available(state, request.application_ref)
    if current.version != request.expected_version:
        raise HTTPException(409, "Enterprise controls changed. Reload before saving.")
    digest_values = {"application_ref": request.application_ref, "controls": request.controls.model_dump(mode="json")}
    if current.configuration_digest:
        digest_values["configuration_digest"] = current.configuration_digest
    updated = EnterpriseGovernance(
        application_ref=request.application_ref, version=current.version + 1,
        controls=request.controls,
        digest=_digest(digest_values), configuration_digest=current.configuration_digest,
        active_control_profile_ref=current.active_control_profile_ref,
        active_control_profile_digest=current.active_control_profile_digest,
        updated_at=utc_now(), updated_by_ref=actor,
    )
    commit_records(state, (
        fence,
        ("governance", request.application_ref, updated,
         current.version if request.application_ref in state.governance else None),
    ))
    return updated


def governance_fence_record(state, application_ref):
    """The next fence record of the application's governance."""
    current = state.governance_fences.get(application_ref)
    updated = GovernanceFence(application_ref=application_ref,
                              version=current.version + 1 if current else 0)
    return ("governance_fences", application_ref, updated, current.version if current else None)


def assert_control_change_available(state, application_ref):
    """Refuse a control change while a deployment review is preparing or executing."""
    active_reviews = [review for review in state.deployment_reviews.values()
                      if review.application_ref == application_ref
                      and review.state in {"preparing", "executing"}]
    active_ci = [
        job for job in state.jobs.values()
        if job.kind == "ci" and job.state in {JobState.QUEUED, JobState.RUNNING}
        and (job.scope_ref == application_ref
             or ((system := state.systems.get(job.scope_ref)) is not None
                 and system.application_ref == application_ref))
    ]
    if active_reviews or active_ci:
        raise HTTPException(409, "Wait for in-flight certification or deployment to finish before changing active controls.")


def profile_governance_findings(state, profile, *, application_ref=None):
    # A not-yet-configured application can establish its first real profile.
    """Governance findings of a control profile for its application."""
    application_ref = application_ref or profile.scope_ref
    if application_ref not in state.governance and application_ref not in state.activations:
        return ()
    baseline = governance(state, application_ref)
    findings = []
    for field, expected in baseline.controls.model_dump(mode="python").items():
        actual = getattr(profile, field)
        if isinstance(expected, tuple):
            compliant = set(expected).issubset(actual)
        else:
            compliant = expected is None or actual == expected
        if not compliant:
            findings.append(field)
    return tuple(findings)


def assert_profile_governance(state, profile, *, application_ref=None):
    """Refuse the profile (422) when it has governance findings."""
    findings = profile_governance_findings(state, profile, application_ref=application_ref)
    if findings:
        raise HTTPException(422, {
            "code": "universal_controls_required",
            "message": "Application controls cannot weaken the enterprise baseline.",
            "fields": findings,
        })


def assert_candidate_governance(state, candidate_ref):
    """Refuse a candidate that is missing, archived or unavailable."""
    candidate = state.candidates.get(candidate_ref)
    availability = state.candidate_availability.get(candidate_ref)
    if candidate is None or candidate_ref in state.archives or (availability and availability.archived):
        raise HTTPException(422, "Candidate is unavailable or archived.")
    system = state.candidate_systems.get(candidate_ref) or state.systems.get(candidate.system_ref)
    if system is None or system.digest != candidate.system_digest:
        raise HTTPException(409, "Candidate composition snapshot is unavailable or changed. Recertify.")
    activation = state.activations.get(system.application_ref)
    if not activation or (activation.profile_ref, activation.digest) != (
        candidate.control_profile_ref, candidate.control_profile_digest,
    ):
        raise HTTPException(409, "Candidate Control binding is stale. Recertify against current controls.")
    profile = state.profiles.get(candidate.control_profile_ref)
    if profile is None:
        raise HTTPException(409, "Candidate Control profile is unavailable.")
    assert_profile_governance(state, profile, application_ref=system.application_ref)
    baseline = governance(state, system.application_ref)
    if baseline.configuration_digest and candidate.owner_configuration_digest != baseline.configuration_digest:
        raise HTTPException(409, "Owner configuration changed or was not certified. Recertify the reviewed configuration before nomination or execution.")
    setup = state.build_setups.get(candidate.system_ref)
    if (setup is not None and candidate.build_setup_digest != setup.digest) or (candidate.build_setup_digest is not None and setup is None):
        raise HTTPException(409, "Build setup changed since certification. Recertify before nomination or execution.")
    if setup is not None:
        from aigp_console_api.operations import ci_setup_detail
        ci_setup_detail(state, system)
    if candidate.governance_digest is not None and candidate.governance_digest != baseline.digest:
        raise HTTPException(409, "Enterprise controls changed since certification. Recertify.")
    from aigp_console_api.marketplace import assert_candidate_eligible

    assert_candidate_eligible(state, candidate, system)
    return candidate, system, baseline


_UNSET = object()


def candidate_use_record(state, candidate_ref, *, archive=False, current=_UNSET):
    """The candidate's next availability record."""
    if current is _UNSET:
        current = state.candidate_availability.get(candidate_ref)
    if current and current.archived:
        raise HTTPException(409, "Candidate was archived; it cannot enter a new deployment.")
    updated = CandidateAvailability(
        candidate_ref=candidate_ref, version=current.version + 1 if current else 0,
        archived=archive,
    )
    return ("candidate_availability", candidate_ref, updated, current.version if current else None)


def nominate(state, candidate_ref, target_ref, actor, key):
    """Nominate a candidate for a target, idempotently."""
    from aigp_console_api.work import commit_records
    digest = _digest({"candidate_ref": candidate_ref, "target_ref": target_ref, "actor": actor})
    existing = state.idempotency.get(key)
    if existing:
        if existing.operation != "build.nominate" or existing.request_digest != digest:
            raise HTTPException(409, "Idempotency key belongs to another request.")
        return state.nominations[existing.result_ref]
    candidate, system, baseline = assert_candidate_governance(state, candidate_ref)
    target = state.targets.get(target_ref)
    if not target or target.application_ref != system.application_ref:
        raise HTTPException(422, "Select a configured deployment target for this application.")
    if candidate.state != "certified" or candidate.signature_ref == "signature:local-development:unsigned":
        raise HTTPException(422, "Nomination requires an adopter-signed certified candidate.")
    from aigp_console_api.qualification import release_key
    release = state.release_records.get(release_key(candidate_ref))
    if release is None or release.stage not in {"approved", "deployed"}:  # Control approves before Execute
        raise HTTPException(409, "Control must approve this release before it is nominated.")
    stamp = utc_now()
    nomination = CandidateNomination(
        nomination_ref=f"nomination:{uuid4()}", candidate_ref=candidate_ref, target_ref=target_ref,
        application_ref=system.application_ref, environment=target.environment,
        nominated_by_ref=actor, nominated_at=stamp, governance_digest=baseline.digest,
    )
    commit_records(state, (
        candidate_use_record(state, candidate_ref),
        ("nominations", nomination.nomination_ref, nomination, None),
        ("idempotency", key, IdempotencyRecord(
            idempotency_key=key, operation="build.nominate", request_digest=digest,
            result_ref=nomination.nomination_ref, secondary_ref=candidate_ref, created_at=stamp,
        ), None),
    ))
    return nomination


def certified_setup_snapshot(state, candidate):
    """Project the certified setup, never the system's mutable current editor."""
    snapshot = candidate.build_setup_snapshot
    if snapshot is None and candidate.build_setup_digest is not None:
        for record in state.idempotency.values():
            if record.operation != "build.submit_ci" or record.secondary_ref != candidate.candidate_ref:
                continue
            command = state.worker_documents.get("command:" + record.result_ref)
            if command is None or command.attributes.get("operation") != "aigp.console.ci.requested":
                continue
            detail = command.attributes.get("detail", {})
            if detail.get("system_ref") != candidate.system_ref or detail.get("build_setup_digest") != candidate.build_setup_digest:
                continue
            try:
                snapshot = BuildSetupSnapshot.model_validate(detail["build_setup"])
            except (KeyError, ValueError):
                continue
            break
    if snapshot is None or snapshot.digest != candidate.build_setup_digest or snapshot.system_ref != candidate.system_ref:
        return None
    values = snapshot.model_dump(mode="json", exclude={"version", "digest", "updated_at", "updated_by_ref"})
    return snapshot if _digest(values) == snapshot.digest else None


def fleet(state, *, include_history=False):
    """Historical verified deployments, never an invented runtime heartbeat."""
    state = _read_snapshot(state, (
        "configured_runtime_observations", "runtime_observations", "deployment_reviews",
        "candidates", "candidate_systems", "systems", "targets", "jobs", "evidence", "health", "idempotency", "worker_documents",
    ))
    result = []
    inventory = {**state.configured_runtime_observations, **state.runtime_observations}
    for review in state.deployment_reviews.values():
        if review.state != "verified":
            continue
        candidate = state.candidates.get(review.candidate_ref)
        target = state.targets.get(review.target_ref)
        if not candidate or not target:
            continue
        snapshot = state.candidate_systems.get(candidate.candidate_ref)
        if snapshot is None:
            current = state.systems.get(candidate.system_ref)
            snapshot = current if current and current.digest == candidate.system_digest else None
        job = state.jobs.get(review.job_ref)
        reference = any(
            (evidence := state.evidence.get(ref)) is not None
            and evidence.category == "Post-deployment data path"
            and evidence.producer == "reference-adoption-worker"
            and evidence.outcome == "passed"
            for ref in review.evidence_refs
        )
        result.append(FleetDeployment(
            deployment_ref=review.review_ref, review_ref=review.review_ref,
            candidate_ref=candidate.candidate_ref, release_id=candidate.release_id,
            system_ref=candidate.system_ref, application_ref=review.application_ref,
            environment=review.environment, target_ref=review.target_ref, provider=target.provider,
            agent_refs=tuple(agent.agent_ref for agent in snapshot.agents) if snapshot else (),
            source_revision=candidate.source_revision, system_digest=candidate.system_digest,
            control_profile_ref=candidate.control_profile_ref,
            control_profile_digest=candidate.control_profile_digest,
            deployed_by_ref=job.requested_by_ref if job else review.requested_by_ref,
            verified_at=review.updated_at, evidence_refs=review.evidence_refs,
            runtime_status="reference-deployed" if reference else "unknown",
            lineage_refs=(candidate.candidate_ref, review.review_ref, review.job_ref, review.journey_ref),
            setup_snapshot=snapshot,
            delivery_setup_snapshot=certified_setup_snapshot(state, candidate),
            marketplace_lineage_snapshot=candidate.marketplace_lineage_snapshot,
        ))
    result.sort(key=lambda item: item.verified_at, reverse=True)
    current_targets = set()
    projected = []
    for item in result:
        key = (item.application_ref, item.environment, item.target_ref)
        status = "superseded" if key in current_targets else "current"
        current_targets.add(key)
        if status == "superseded" and not include_history:
            continue
        execution_job = state.jobs.get(item.lineage_refs[2])
        observation_start = execution_job.created_at if execution_job else item.verified_at
        matching_health = sorted(
            (health for health in state.health.values()
             if (health.scope_ref, health.application_ref, health.candidate_ref, health.target_ref, health.deployment_ref)
             == (item.environment, item.application_ref, item.candidate_ref, item.target_ref, item.deployment_ref)
             and health.observed_at >= observation_start),
            key=lambda health: health.observed_at, reverse=True,
        )
        health = matching_health[0] if matching_health and status == "current" else None
        observations = sorted(
            (observation for observation in inventory.values()
             if observation.candidate_ref == item.candidate_ref
             and (observation.deployment_ref is None or observation.deployment_ref == item.deployment_ref)
             and observation.target_ref == item.target_ref
             and observation.application_ref == item.application_ref
             and observation.environment == item.environment
             and (item.setup_snapshot is None
                  or set(observation.agent_refs).issubset(item.agent_refs))),
            key=lambda observation: observation.observed_at, reverse=True,
        )
        observation = observations[0] if observations and status == "current" else None
        stamp = utc_now()
        fresh = (observation is not None
                 and item.verified_at <= observation.observed_at <= stamp < observation.expires_at)
        updated = {
            "deployment_status": status,
            "runtime_status": item.runtime_status if status == "current" else "unknown",
            "health_status": ("unknown" if health.observed_at > stamp else "stale" if health.expires_at <= stamp else health.status) if health else "unknown",
            "health_observed_at": health.observed_at if health else None,
            "freshness_seconds": max(0, int((utc_now() - health.observed_at).total_seconds())) if health else None,
        }
        if observation:
            updated.update(
                runtime_status=observation.runtime_status if fresh else "unknown",
                telemetry_status="fresh" if fresh else "stale",
                runtime_owner_ref=observation.owner_ref, runtime_location_ref=observation.location_ref,
                runtime_observed_at=observation.observed_at, runtime_expires_at=observation.expires_at,
                runtime_observation_ref=observation.observation_ref, runtime_source=observation.source,
                runtime_agent_refs=observation.agent_refs, runtime_evidence_refs=observation.evidence_refs,
            )
        projected.append(item.model_copy(update=updated))
    return projected


def _contains(document, ref):
    if hasattr(document, "model_dump"):
        document = document.model_dump(mode="json")
    if isinstance(document, Mapping):
        return any(_contains(key, ref) or _contains(value, ref) for key, value in document.items())
    if isinstance(document, (list, tuple)):
        return any(_contains(value, ref) for value in document)
    return document == ref


def _read_snapshot(state, names):
    """Read each remote collection once; classification performs no I/O."""
    return SimpleNamespace(**{
        name: dict(getattr(state, name).items()) for name in names
    })


def _candidate_references(document, candidates):
    if hasattr(document, "model_dump"):
        document = document.model_dump(mode="json")
    found = set()
    stack = [document]
    while stack:
        value = stack.pop()
        if isinstance(value, Mapping):
            stack.extend(value.keys())
            stack.extend(value.values())
        elif isinstance(value, (list, tuple)):
            stack.extend(value)
        elif isinstance(value, str) and value in candidates:
            found.add(value)
    return found


_RETENTION_COLLECTIONS = (
    "candidates", "candidate_systems", "systems", "archives", "deployment_reviews",
    "promotions", "nominations", "idempotency", "jobs", "worker_documents",
    "evidence", "approvals",
    "profiles", "drafts", "governance", "runtime_observations", "configured_runtime_observations",
)


def retention_preview(state, applications):
    """Unused projections may leave the board; immutable creation proof remains."""
    state = _read_snapshot(state, _RETENTION_COLLECTIONS)
    rows = []
    visible_candidates = [
        item for item in state.candidates.values()
        if item.candidate_ref not in state.archives
        and (system := state.candidate_systems.get(item.candidate_ref) or state.systems.get(item.system_ref)) is not None
        and system.application_ref in applications
    ]
    visible_reviews = [
        item for item in state.deployment_reviews.values()
        if item.review_ref not in state.archives and item.application_ref in applications
    ]
    candidate_refs = {item.candidate_ref for item in visible_candidates}
    referenced = {}
    for name in ("deployment_reviews", "promotions", "nominations", "jobs",
                 "idempotency", "worker_documents", "evidence", "systems",
                 "candidate_systems", "profiles", "drafts", "governance",
                 "runtime_observations", "configured_runtime_observations"):
        index = {ref: [] for ref in candidate_refs}
        for item in getattr(state, name).values():
            for ref in _candidate_references(item, candidate_refs):
                index[ref].append(item)
        referenced[name] = index
    own_ci_jobs_by_candidate = {ref: set() for ref in candidate_refs}
    for record in state.idempotency.values():
        if record.operation == "build.submit_ci" and record.secondary_ref in candidate_refs:
            own_ci_jobs_by_candidate[record.secondary_ref].add(record.result_ref)
    execution_journeys = {job.journey_ref for job in state.jobs.values()
                          if job.kind == "deployment-execute"}
    keep_refs = set()
    for kind, items, ref_field in (
        ("candidate", visible_candidates, "candidate_ref"),
        ("deployment-review", visible_reviews, "review_ref"),
    ):
        states = {item.state for item in items}
        for status in states:
            newest = sorted((item for item in items if item.state == status),
                            key=lambda item: item.created_at, reverse=True)[:2]
            keep_refs.update(getattr(item, ref_field) for item in newest)
    for candidate in visible_candidates:
        ref = candidate.candidate_ref
        reasons = []
        for name in ("deployment_reviews", "promotions", "nominations"):
            if referenced[name][ref]:
                reasons.append(f"referenced-by-{name.replace('_', '-')}")
        for name in ("systems", "candidate_systems", "profiles", "drafts", "governance",
                     "runtime_observations", "configured_runtime_observations"):
            if referenced[name][ref]:
                reasons.append(f"referenced-by-{name.replace('_', '-')}")
        own_ci_jobs = own_ci_jobs_by_candidate[ref]
        if any(item.job_ref not in own_ci_jobs for item in referenced["jobs"][ref]):
            reasons.append("referenced-by-job")
        if any(not (
            item.operation == "build.submit_ci" and item.secondary_ref == ref
            and (job := state.jobs.get(item.result_ref)) is not None
            and job.state in {JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED}
        )
               for item in referenced["idempotency"][ref]):
            reasons.append("referenced-by-idempotency")
        if any(True for item in referenced["worker_documents"][ref]
               if item.document_ref not in {"command:" + job for job in own_ci_jobs}):
            reasons.append("referenced-by-worker-command")
        if any(item.evidence_ref not in candidate.evidence_refs for item in referenced["evidence"][ref]):
            reasons.append("referenced-by-evidence")
        disposition = "protected" if reasons else "keep" if ref in keep_refs else "archive"
        rows.append(RetentionItem(ref=ref, kind="candidate", state=candidate.state,
                                  disposition=disposition, reasons=tuple(reasons)))
    now = utc_now()
    for review in visible_reviews:
        reasons = []
        if review.state == "verified":
            reasons.append("verified-deployment-lineage")
        if review.review_ref in state.approvals:
            reasons.append("approval-history")
        if review.state in {"preparing", "executing", "approved"}:
            reasons.append("active-or-approved-deployment")
        if review.state == "ready" and (review.expires_at is None or review.expires_at > now):
            reasons.append("unexpired-plan")
        lease = state.worker_documents.get(f"environment-lease:{review.target_ref}")
        if lease and _contains(lease, review.review_ref):
            reasons.append("provider-preview-lease-requires-discard")
        if review.journey_ref in execution_journeys:
            reasons.append("execution-history")
        disposition = "protected" if reasons else "keep" if review.review_ref in keep_refs else "archive"
        rows.append(RetentionItem(ref=review.review_ref, kind="deployment-review", state=review.state,
                                  disposition=disposition, reasons=tuple(reasons)))
    rows.sort(key=lambda item: (item.kind, item.ref))
    digest = _digest({"items": [item.model_dump(mode="json") for item in rows]})
    visible_archives = []
    for ref, archive in state.archives.items():
        if archive.kind == "candidate":
            candidate = state.candidates.get(ref)
            system = ((state.candidate_systems.get(ref) or state.systems.get(candidate.system_ref))
                      if candidate else None)
            permitted = system is not None and system.application_ref in applications
        else:
            review = state.deployment_reviews.get(ref)
            permitted = review is not None and review.application_ref in applications
        if permitted:
            visible_archives.append(ref)
    return RetentionPreview(preview_digest=digest, items=tuple(rows),
                            archived_refs=tuple(sorted(visible_archives)))


def apply_retention(state, digest, actor, applications):
    """Apply the retention preview whose digest the caller confirmed."""
    from aigp_console_api.work import commit_records
    preview = retention_preview(state, applications)
    if preview.preview_digest != digest:
        raise HTTPException(409, "Retention dependencies changed. Review the new preview.")
    archives = [item for item in preview.items if item.disposition == "archive"]
    # CAS fences ensure nomination/preparation cannot race an archival, even
    # across separate API Lambda processes. Review versions fence human decisions.
    for offset in range(0, len(archives), 40):
        # Capture each CAS version before the fresh dependency snapshot. A
        # concurrent user command changes the fence and cancels this transaction.
        fences = dict(state.candidate_availability.items())
        reviews = dict(state.deployment_reviews.items())
        current_preview = retention_preview(state, applications)
        current_items = {row.ref: row for row in current_preview.items}
        records = []
        for item in archives[offset:offset + 40]:
            fence = fences.get(item.ref) if item.kind == "candidate" else None
            review = reviews.get(item.ref) if item.kind == "deployment-review" else None
            current_item = current_items.get(item.ref)
            if current_item is None or current_item.disposition != "archive":
                raise HTTPException(409, "Retention dependencies changed during archival.")
            record = ArchiveRecord(
                archive_ref=f"archive:{uuid4()}", object_ref=item.ref, kind=item.kind,
                archived_at=utc_now(), archived_by_ref=actor,
                reason="Unused projection beyond the two most recent entries in its column; immutable proof retained.",
            )
            records.append(("archives", item.ref, record, None))
            if item.kind == "candidate":
                records.append(candidate_use_record(state, item.ref, archive=True, current=fence))
            else:
                records.append(("deployment_reviews", item.ref,
                                review.model_copy(update={"version": review.version + 1}), review.version))
        if records:
            commit_records(state, tuple(records))
    return retention_preview(state, applications)


def session_visibility(actions):
    """Persona roles and visible sections for the session's actions."""
    all_actions = "*" in actions
    admin = all_actions or "governance:manage" in actions or "control:activate" in actions
    builder = all_actions or "build:edit" in actions
    operator = all_actions or any(action in actions for action in (
        "execute:prepare", "execute:approve", "execute:promote",
    ))
    # The Owner (platform) persona (CON-3): users, personas, spokes and Console settings.
    identity_admin = all_actions or "identity:manage" in actions or "settings:manage" in actions
    # The super user (console-superuser): the Owner's actions plus every plane's reads.
    superuser = all_actions or (identity_admin and all(action in actions for action in (
        "control:read", "build:read", "execute:read", "fleet:read")))
    roles = tuple(name for name, enabled in (
        ("identity-admin", identity_admin), ("admin", admin), ("builder", builder), ("operator", operator),
        ("superuser", superuser),
    ) if enabled)
    sections = ["overview"] if actions else []
    if all_actions or "releases:read" in actions or "build:read" in actions:
        sections.append("releases")
    if admin:
        sections.append("control")
    if builder:
        sections.append("build")
    if operator:
        sections.append("execute")
    if all_actions or "fleet:read" in actions or "execute:read" in actions:
        sections.append("fleet")
    return roles, tuple(sections)


def retire_nomination(state, item, request, actor, key):
    """Withdraw a future deployment nomination; retain runtime and immutable proof."""
    from aigp_console_api.work import commit_records
    digest = _digest({"nomination_ref": item.nomination_ref, "request": request.model_dump(mode="json"), "actor": actor})
    record = state.idempotency.get(key)
    if record:
        if record.operation != "execute.retire-nomination" or record.request_digest != digest:
            raise HTTPException(409, "Idempotency key belongs to another request.")
        return state.nominations[record.result_ref]
    availability = state.candidate_availability.get(item.candidate_ref)
    if item.state != "nominated" or item.nominated_at != request.expected_nominated_at or item.governance_digest != request.expected_governance_digest:
        raise HTTPException(409, "Nomination changed. Reload before retiring.")
    if any(review.candidate_ref == item.candidate_ref and review.target_ref == item.target_ref
           and review.state in {"preparing", "executing"} for review in state.deployment_reviews.values()):
        raise HTTPException(409, "Wait for in-flight preparation or execution before retiring a nomination.")
    updated = item.model_copy(update={"state": "retired", "version": item.version + 1, "retired_by_ref": actor,
                                    "retired_at": utc_now(), "retirement_reason": request.reason})
    commit_records(state, (candidate_use_record(state, item.candidate_ref, current=availability),
        ("nominations", item.nomination_ref, updated, item.version),
        ("idempotency", key, IdempotencyRecord(idempotency_key=key, operation="execute.retire-nomination",
            request_digest=digest, result_ref=item.nomination_ref, created_at=utc_now()), None)))
    return updated
