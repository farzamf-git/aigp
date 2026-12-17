"""The use-case registry (decision 14, T8.5): ConsoleStateTable kind ``use_cases`` owns every use-case record.

An Admin prepares a record version; a second Admin approves it (the preparer never approves), unless the hardening
profile sets ``use_case_approvers`` to one (demo, owner 2026-12-07): then the preparer may approve and the record says
"single-approver (demo)". The approval writes the
approved head, the version row and the record's derived scopes in one transaction. Every version stays in
``use-case-versions`` with who and why. np.toml ``[[use_cases]]`` is only the bootstrap seed (use_case_kit.py
seed-use-cases). The ``UseCase`` model is the one schema; infra/tools/use_cases.py imports it from here.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import datetime
from typing import Annotated, Any, Literal, Protocol

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.contracts import ScopeRef, utc_now
from aigp_console_api.demo_mode import hardening_profile

LOGGER = logging.getLogger(__name__)
_FROZEN = ConfigDict(frozen=True, extra="forbid")
Environment = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,31}$")]
TargetName = Annotated[str, Field(pattern=r"^([0-9a-zA-Z][-]?){1,100}$")]
KeyArn = Annotated[str, Field(pattern=r"^arn:aws[a-z-]*:kms:[a-z0-9-]+:[0-9]{12}:key/[0-9a-f-]{36}$")]
Group = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[\w\-]+$")]
# The binding stack's per-use-case values (T8.13): the kit's stage ResourcePrefixes and its Runtime and KB role names.
Stage = Annotated[str, Field(pattern=r"^[a-z]{1,16}$")]
ResourcePrefix = Annotated[str, Field(pattern=r"^[a-z][a-z0-9]{2,15}$")]
RoleName = Annotated[str, Field(pattern=r"^[A-Za-z0-9+=.@_-]{1,64}$")]
StageRoleArn = Annotated[str, Field(pattern=r"^arn:aws[a-z-]*:iam::[0-9]{12}:role/aigp-np-stage-[A-Za-z0-9+=,.@_-]+$")]


# A use case's kit repository at a pinned commit.
class Kit(BaseModel):
    model_config = _FROZEN
    repository: str = Field(pattern=r"^https://[^\s]+\.git$")
    commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    path: str = Field(min_length=1)  # the kit inside the checkout
    local_path: str | None = Field(default=None, min_length=1)

    @property
    def label(self) -> str:
        """The checkout's name: the repository name (value-owners.yaml ``<label>:<path>`` locations)."""
        return self.repository.rstrip("/").rsplit("/", 1)[1].removesuffix(".git")


# A use case's identity and kit.
class UseCase(BaseModel):
    model_config = _FROZEN
    id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,31}$")
    use_case_ref: str = Field(pattern=r"^use-case:[a-z][a-z0-9-]{0,31}$")
    application_ref: str = Field(pattern=r"^application:[a-z][a-z0-9-]{0,31}$")
    display_name: str = Field(min_length=1, max_length=200)
    try_agent_target: str = Field(pattern=r"^kit:[a-z][a-z0-9]{0,31}/[A-Za-z0-9]+\.[A-Za-z0-9]+$")
    # The generated settings bundle's generator_version (the agent's bundle.expected.json pins it).
    generator: str = Field(pattern=r"^[a-z][a-z0-9-]{0,63}$")
    # The np.toml stack step that deploys this use case's tagged inference profiles, if any.
    inference_profiles_step: str | None = None
    # The shared Gateway limit's requests per minute for this use case's client on each target (T10.7: the record
    # owns it; host.py use-case-rate-limit applies it), and the "<stack>/<Output>" SSM suffix of that client's ID.
    # None: no AIGP rate limit.
    gateway_requests_per_minute: int | None = Field(default=None, ge=1, le=10_000_000)
    gateway_client_from_ssm: str | None = Field(default=None, pattern=r"^[a-z0-9-]+/[A-Za-z0-9]+$")
    # The Dogwood tool rate limit of this use case's agent tool routes (use_case_kit.py tool-rate-limit reads it from
    # the approved record), calls per
    # conversation per hour; None: no tool-rate-limit policy.
    tool_calls_per_hour: int | None = Field(default=None, ge=1, le=100_000)
    # T8.4b: who owns the use case and the class of data it handles, for its approved Gateway client (host.py
    # record_approved). None: no client is built for the record.
    owner_ref: str | None = Field(default=None, pattern=r"^owner:[a-z][a-z0-9-]{0,63}$")
    data_classification_ref: str | None = Field(default=None, pattern=r"^classification:[a-z][a-z0-9-]{0,63}$")
    # The spoke this use case belongs to (owner decision 2026-12-09: spoke membership is this field, enforced by Cedar,
    # no Cognito group); host.py record_approved sets the approved client's spoke_ref from it.
    spoke_ref: str | None = Field(default=None, pattern=r"^spoke:[a-z][a-z0-9-]{1,40}[a-z0-9]$")
    # T10.12: the models this use case may call, the application profiles the Control model route created (Control).
    model_routes: tuple[Annotated[str, Field(pattern=r"^arn:aws[a-z-]*:bedrock:[a-z0-9-]+:[0-9]{12}:"
                                              r"application-inference-profile/[a-z0-9]{1,64}$")], ...] = Field(
        default=(), max_length=20)
    kit: Kit

    @model_validator(mode="after")
    def _rate_limit_names_its_client(self) -> UseCase:
        # A client without a rate is allowed: applying that record removes its entry (T10.7).
        if self.gateway_requests_per_minute is not None and self.gateway_client_from_ssm is None:
            raise ValueError("gateway_requests_per_minute needs gateway_client_from_ssm")
        return self

    def environment_scope_ref(self, environment: str) -> str:
        """The approved client's routing scope (Pause and Restore), named for the use case and environment."""
        return f"application-environment:{self.application_ref.removeprefix('application:')}-{environment}"


class UseCaseGrants(ImmutableSchema):
    """Which persona groups get the use case's application scope and its environment scopes."""
    application: tuple[Group, ...] = Field(default=(), max_length=20)
    environment: tuple[Group, ...] = Field(default=(), max_length=20)


# One version of a use case record.
class UseCaseRecord(ImmutableSchema):
    use_case: UseCase
    environments: tuple[Environment, ...] = Field(min_length=1, max_length=10)
    grants: UseCaseGrants
    # The resolved Gateway target name "Try the agent" calls, and the use case's key (T8.5b readers).
    try_agent_target_name: TargetName | None = None
    key_arn: KeyArn | None = None
    # The use case's CloudFormation service role per stage, the only roles the hook-up flow passes (hookup_lambda).
    stage_service_role_arns: tuple[StageRoleArn, ...] = Field(default=(), max_length=10)
    resource_prefixes: dict[Stage, ResourcePrefix] = Field(default_factory=dict, max_length=10)
    budget_role_names: tuple[RoleName, ...] = Field(default=(), max_length=30)
    version: int = Field(ge=1)
    status: Literal["pending", "approved"]
    reason: str = Field(min_length=1, max_length=500)
    prepared_by: str
    prepared_at: datetime
    approved_by: str | None = None
    approved_at: datetime | None = None
    approval_note: str | None = None  # "single-approver (demo)" when the preparer approved under a one-approver profile


class BindingPlan(ImmutableSchema):
    """A planned binding change set waiting for the Controller (T8.13, kind ``binding_plans``): the provisioning flow's
    review step writes it; the Controller approves its exact ``digest`` and the Console sends ``task_token``."""
    use_case_id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,31}$")
    version: int = Field(ge=1)
    change_set_id: str = Field(min_length=1, max_length=1600)
    digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    stack_name: str  # stack_name, parameters, tags, template_sha256 and changes are what plan_digest covers
    parameters: tuple[dict[str, Any], ...]
    tags: tuple[dict[str, Any], ...]
    template_sha256: str
    changes: tuple[dict[str, Any], ...]
    task_token: str = Field(min_length=1, max_length=4096)


class BindingReceipt(ImmutableSchema):
    """The read-back receipt of one record version's binding stack (T8.13b, kind ``binding_receipts``, key
    version_key): only ``status`` PROVISIONED marks that record's binding provisioned (evidence-retention receipts)."""
    use_case_id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,31}$")
    version: int = Field(ge=1)
    status: Literal["PROVISIONED", "NOT_PROVISIONED"]
    template: dict[str, str]  # the pinned S3Pin the stack was planned from
    change_set_id: str
    digest: str
    approved_by: str
    stack_id: str
    stack_status: str
    resources: tuple[dict[str, Any], ...]  # DescribeStackResources, as AWS returned it
    outputs: dict[str, str]
    mismatches: tuple[str, ...] = ()
    checked_at: datetime


# A draft version of a use case record.
class PrepareUseCase(ImmutableSchema):
    use_case: UseCase
    environments: tuple[Environment, ...] = Field(min_length=1, max_length=10)
    grants: UseCaseGrants
    try_agent_target_name: TargetName | None = None
    key_arn: KeyArn | None = None
    stage_service_role_arns: tuple[StageRoleArn, ...] = Field(default=(), max_length=10)
    resource_prefixes: dict[Stage, ResourcePrefix] = Field(default_factory=dict, max_length=10)
    budget_role_names: tuple[RoleName, ...] = Field(default=(), max_length=30)
    reason: str = Field(min_length=1, max_length=500)


def version_key(use_case_id: str, version: int) -> str:
    """The state key of a use case version."""
    return f"{use_case_id}@{version:06d}"


def use_case_scopes(use_case: UseCase, environments: tuple[str, ...], domain: str) -> tuple[ScopeRef, ...]:
    """The scopes a record derives: its application scope and one routing scope per environment (write_scopes)."""
    return (ScopeRef(scope_type="application", safe_ref=use_case.application_ref, display_name=use_case.display_name,
                     security_domain_ref=domain),
            *(ScopeRef(scope_type="application", safe_ref=use_case.environment_scope_ref(name),
                       display_name=f"{use_case.display_name} in environment:{name}",
                       parent_ref=use_case.application_ref, environment=f"environment:{name}",
                       security_domain_ref=domain) for name in environments))


def scope_writes(state, scopes: tuple[ScopeRef, ...]) -> tuple:
    """Create-only scope writes; an equal existing scope is kept, another one refuses (409)."""
    writes = []
    for scope in scopes:
        found = state.scopes.get(scope.safe_ref)
        if found is None:
            writes.append(("scopes", scope.safe_ref, scope, None))
        elif found != scope:
            raise HTTPException(409, f"Scope {scope.safe_ref} already exists with other content.")
    return tuple(writes)


def prepare(state, body: PrepareUseCase, actor: str) -> UseCaseRecord:
    """Store the next draft version of the use case."""
    from aigp_console_api.work import commit_records

    head = state.use_cases.get(body.use_case.id)
    if head is not None and (head.use_case.use_case_ref, head.use_case.application_ref) != (
            body.use_case.use_case_ref, body.use_case.application_ref):
        raise HTTPException(422, "A new version keeps the use case's use_case_ref and application_ref.")
    for other in state.use_cases.values():
        if other.use_case.id != body.use_case.id and {other.use_case.use_case_ref, other.use_case.application_ref} & {
                body.use_case.use_case_ref, body.use_case.application_ref}:
            raise HTTPException(409, f"Use case {other.use_case.id} already holds this reference.")
    record = UseCaseRecord(**body.model_dump(), version=(head.version if head else 0) + 1, status="pending",
                           prepared_by=actor, prepared_at=utc_now())
    commit_records(state, (("use_case_versions", version_key(record.use_case.id, record.version), record, None),))
    return record


SINGLE_APPROVER = "single-approver (demo)"


def required_approvers() -> int:
    """The hardening profile's ``use_case_approvers``: 1 only when it reads exactly 1; anything else fails closed to 2."""
    try:
        value = hardening_profile()[1].get("use_case_approvers")
    except Exception:  # an unreadable profile keeps separation of duties
        LOGGER.warning("use_case_registry.approvers_unreadable", exc_info=True)
        return 2
    return 1 if type(value) is int and value == 1 else 2


def approve(state, use_case_id: str, version: int, actor: str, domain: str) -> UseCaseRecord:
    """Approve a draft version and make it the head."""
    from aigp_console_api.work import commit_records

    draft = state.use_case_versions.get(version_key(use_case_id, version))
    if draft is None or draft.status != "pending":
        raise HTTPException(404, "No pending version of this use case.")
    single = draft.prepared_by == actor
    if single and required_approvers() != 1:
        raise HTTPException(403, {"code": "separation_of_duties", "message": "The preparer cannot approve it."})
    head = state.use_cases.get(use_case_id)
    if (head.version if head else 0) != version - 1:
        raise HTTPException(409, "The use case changed since this version was prepared.")
    approved = draft.model_copy(update={"status": "approved", "approved_by": actor, "approved_at": utc_now(),
                                         "approval_note": SINGLE_APPROVER if single else None})
    commit_records(state, (
        ("use_case_versions", version_key(use_case_id, version), approved, version),
        ("use_cases", use_case_id, approved, head.version if head else None),
        *scope_writes(state, use_case_scopes(approved.use_case, approved.environments, domain)),
    ))
    return approved


# Delete a use case, with a reason.
class DeleteUseCase(ImmutableSchema):
    reason: str = Field(min_length=1, max_length=500)


class UseCaseDeletion(ImmutableSchema):
    """The append-only receipts of one use-case deletion (kind ``use-case-deletions``, never updated, kept after the
    records are gone): ``started`` at ``<id>@<deleted_at>`` before any record is removed, then ``completed`` or
    ``failed`` at ``<id>@<deleted_at>#<status>`` naming every delete done and, when failed, the step that failed."""
    use_case_id: str
    use_case_ref: str
    application_ref: str
    versions: tuple[int, ...]
    records_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    reason: str
    deleted_by: str
    deleted_at: datetime
    # Leftovers keyed to this use case's id, removed with the versions once nothing live holds it ("binding plan <id>").
    removed: tuple[str, ...] = ()
    status: Literal["started", "completed", "failed"] = "started"  # receipts before 12 Dec were written before deleting
    deleted: tuple[str, ...] = ()  # "<kind> <key>" of each delete done, in order
    failed_step: str | None = None


class LiveResourceProbe(Protocol):
    """Names the AWS resources of these record versions that still exist (the binding stack aigp-np-uc-<id>, stage
    stacks and roles, budget roles, Gateway targets, Agent Registry entries). Raises when it cannot tell."""

    def live(self, records: tuple[UseCaseRecord, ...]) -> tuple[str, ...]:
        """The names of the records' resources that still exist."""


# Console state that holds a use case's hook-up bindings, Gateway targets and registry entries.
_STATE_HOLDERS = ("hookups", "targets", "systems", "candidates", "nominations")


def has_key(mapping, key: str) -> bool:
    """Whether the mapping holds ``key``, from its keys alone: ``in`` would parse the record, and a record in an
    older shape (np uc2/uc3 binding plans of 8 Dec) would fail the check instead of being found."""
    return any(item == key for item in mapping)


def state_holders(state, use_case: UseCase) -> list[str]:
    """Console records that still name the use case (by its exact use_case_ref or application_ref). The use case's
    own binding plan is not one: delete removes it once the binding stack is gone, and refuses while it exists."""
    refs = (f'"{use_case.use_case_ref}"', f'"{use_case.application_ref}"')
    found: list[str] = []
    for name in _STATE_HOLDERS:
        found += [f"{name} {key}" for key, value in getattr(state, name).items()
                  if any(ref in value.model_dump_json() for ref in refs)]
    return found


def delete(state, use_case_id: str, body: DeleteUseCase, actor: str, *, protected: frozenset[str],
           probe: LiveResourceProbe | None) -> UseCaseDeletion:
    """Delete every record version of a use case (owner decision 12 Dec), fail closed: never a protected (demo)
    use case, never while anything live still holds it, and the receipt is committed before the first delete."""
    from aigp_console_api.work import commit_records

    if not protected:
        raise HTTPException(503, "No demo use case is configured (AIGP_CONSOLE_DEMO_USE_CASE): deletion is off.")
    if use_case_id in protected:
        raise HTTPException(409, f"{use_case_id} is the demo use case; it is never deleted.")
    keys = sorted(key for key, item in state.use_case_versions.items() if item.use_case.id == use_case_id)
    if not keys:
        raise HTTPException(404, "No record version of this use case.")
    records = tuple(state.use_case_versions[key] for key in keys)
    use_case = records[-1].use_case
    if probe is None:
        raise HTTPException(503, "No live-resource check is configured for this Console: run the use-case teardown "
                                 "(host.py down / teardown-plan --use-case) and wire the check before deleting.")
    try:
        holders, stacks = state_holders(state, use_case), list(probe.live(records))
        plan = has_key(state.binding_plans, use_case_id)
    except Exception as error:
        LOGGER.warning("use_case_registry.delete_probe_failed", exc_info=True)
        raise HTTPException(503, "The live-resource check failed; nothing was deleted.") from error
    # Hook-ups, targets, systems, candidates and nominations stay refusals: they can hold a run or be shared.
    live = [*holders, *([f"binding plan {use_case_id}"] if plan and stacks else []), *stacks]
    if live:
        raise HTTPException(409, {"code": "live_resources", "message": "Tear these down first; nothing was deleted.",
                                  "resources": live})
    digest = hashlib.sha256(json.dumps([item.model_dump(mode="json") for item in records], sort_keys=True,
                                       separators=(",", ":")).encode()).hexdigest()
    receipt = UseCaseDeletion(use_case_id=use_case_id, use_case_ref=use_case.use_case_ref,
                              application_ref=use_case.application_ref,
                              versions=tuple(item.version for item in records), records_digest=f"sha256:{digest}",
                              reason=body.reason, deleted_by=actor, deleted_at=utc_now(),
                              removed=(f"binding plan {use_case_id}",) if plan else ())
    key = f"{use_case_id}@{receipt.deleted_at.isoformat()}"
    commit_records(state, (("use_case_deletions", key, receipt, None),))
    # The approved head goes first, so a stop part-way leaves no approved record behind.
    steps = [("use_cases", use_case_id), *(("use_case_versions", item) for item in keys),
             *([("binding_plans", use_case_id)] if plan else [])]
    done: list[str] = []
    failed: str | None = None
    with state.lock:
        for kind, item in steps:
            try:
                mapping = getattr(state, kind)
                if has_key(mapping, item):
                    del mapping[item]  # del, not pop: pop parses the record first
                done.append(f"{kind} {item}")
            except Exception:
                LOGGER.warning("use_case_registry.delete_step_failed", exc_info=True)
                failed = f"{kind} {item}"
                break
    status = "failed" if failed else "completed"
    outcome = receipt.model_copy(update={"status": status, "deleted": tuple(done), "failed_step": failed})
    commit_records(state, (("use_case_deletions", f"{key}#{status}", outcome, None),))
    if failed:
        raise HTTPException(503, {"code": "delete_incomplete", "message": f"The delete stopped at {failed}; the "
                                  "receipt names what was removed. Retry once the cause is fixed.",
                                  "receipt": f"{key}#failed", "deleted": done})
    return outcome


class RecordReader:
    """The approved records the Console reads (T8.5b): re-read every 45 s; with no good read for 120 s it holds
    none, so an unreadable record grants nothing (the interceptors' poll and refusal, override_reader.py)."""

    def __init__(self, state, *, clock=time.monotonic, refresh_seconds=45.0, refuse_after_seconds=120.0) -> None:
        self._state, self._clock, self._refresh, self._refuse = state, clock, refresh_seconds, refuse_after_seconds
        self._records: tuple[UseCaseRecord, ...] = ()
        self._read_at: float | None = None

    def records(self) -> tuple[UseCaseRecord, ...]:
        """The approved records, re-read after the refresh interval."""
        now = self._clock()
        if self._read_at is None or now - self._read_at >= self._refresh:
            try:
                self._records = tuple(item for item in self._state.use_cases.values() if item.status == "approved")
                self._read_at = now
            except Exception:  # any read failure: keep the last good read until it is too old, then hold none
                LOGGER.exception("use-case registry read failed")
        if self._read_at is None or now - self._read_at > self._refuse:
            return ()
        return self._records

    def group_scopes(self) -> dict[str, list[str]]:
        """Each record's application scope and environment scopes, for the groups its grants name."""
        scopes: dict[str, list[str]] = {}
        for item in self.records():
            for group in item.grants.application:
                scopes.setdefault(group, []).append(item.use_case.application_ref)
            for group in item.grants.environment:
                scopes.setdefault(group, []).extend(item.use_case.environment_scope_ref(name)
                                                    for name in item.environments)
        return scopes

    def get(self, use_case_ref: str) -> str | None:
        """The Try-the-agent Gateway target of a use case (try_agent_routes reads it as its target map)."""
        return next((item.try_agent_target_name for item in self.records()
                     if item.use_case.use_case_ref == use_case_ref), None)

    def key_arns(self) -> frozenset[str]:
        """The KMS key ARNs of the approved records."""
        return frozenset(item.key_arn for item in self.records() if item.key_arn)


__all__ = ["BindingPlan", "RecordReader", "Kit", "PrepareUseCase", "UseCase", "UseCaseGrants", "UseCaseRecord", "approve", "prepare",
           "scope_writes", "use_case_scopes", "version_key"]
