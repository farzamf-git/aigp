"""Admin routes: users, personas, spokes, identity providers and Console settings (plan WP CON-3).

Users live in the existing AIGP Cognito pool; nothing here creates a pool or a group (the Controller
creates spokes, v10.6). Cognito admin IAM scopes only to the pool ARN, so every group name passes the one
prefix guard (``identity_prefix_guard``, G6a) before any Cognito call, and a user who belongs to a group
outside ``console-*`` and ``spoke-*`` (another demo's user) is never changed. Disable and enable act only on a user
in a ``console-*`` group, never on the caller, and never disable the last enabled Super user. The shared pool is
add-only for AIGP (owner decision 12 Dec): the route makes no Cognito write; it returns the owner's commands. A membership change revokes
the user's refresh tokens; an access token already issued stays valid as a JWT until it expires, so every
mutating call here re-resolves the caller's current groups first (race fix L4).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shlex
from typing import Annotated, Any, Literal, Protocol

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.auth import (
    ConsolePrincipal,
    _gateway_claims,
    _json_mapping,
    development_auth,
    resolve_principal,
)
from aigp_console_api.contracts import utc_now
from aigp_console_api.demo_mode import hardening_profile
from aigp_console_api.identity_prefix_guard import assert_managed_group
from aigp_console_api.use_case_registry import (
    DeleteUseCase,
    LiveResourceProbe,
    PrepareUseCase,
    UseCaseDeletion,
    UseCaseRecord,
)
from aigp_console_api.use_case_registry import approve as approve_use_case
from aigp_console_api.use_case_registry import delete as delete_use_case
from aigp_console_api.use_case_registry import prepare as prepare_use_case

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]
LOGGER = logging.getLogger(__name__)
_EMAIL = r"[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,24}"
_GROUP = Field(min_length=1, max_length=128, pattern=r"[\w\-]+")
MAX_GROUPS = 40
# The Super user group (config/roles.json personas.superuser); disabling its last enabled member is refused.
SUPERUSER_GROUP = "console-superuser"
PROVISIONING_ATTEMPTS = 5  # bounded retries of a failed record version (each a fresh Standard execution name)

# Identity providers as data: Cognito is the one implemented today (plan WP CON-3 Goal).
IDENTITY_PROVIDERS = (
    ("cognito", "Amazon Cognito user pool", "implemented"),
    ("saml", "SAML 2.0 federation", "to be implemented"),
    ("oidc", "OpenID Connect federation", "to be implemented"),
    ("social", "Social sign-in", "to be implemented"),
)


class GroupRefused(PermissionError):
    """A group or user outside the Console's ``console-*`` and ``spoke-*`` groups."""


class GroupNotFound(LookupError):
    """The named group does not exist in the pool."""


class IdentityAdmin(Protocol):
    """Cognito calls the Admin screens need, on one pool; no group create or delete."""

    def list_groups(self) -> tuple[list[str], bool]:
        """Group names and whether the listing is complete."""

    def list_users(self, group: str) -> tuple[list[dict[str, Any]], bool]:
        """The group's users and whether the listing is complete."""

    def get_user(self, username: str) -> dict[str, Any] | None:
        """One user's attributes, or None when the user does not exist."""

    def user_groups(self, username: str) -> list[str]:
        """The names of the groups the user belongs to."""

    def create_user(self, username: str, email: str, *, resend: bool) -> dict[str, Any]:
        """Create the user and send (or resend) the invitation."""

    def add_to_group(self, username: str, group: str) -> None:
        """Add the user to the group."""

    def remove_from_group(self, username: str, group: str) -> None:
        """Remove the user from the group."""

    def sign_out(self, username: str) -> None:
        """Revoke the user's refresh tokens on every device."""

    def pool(self) -> dict[str, str]:
        """The pool's identifiers shown on the Identity screen."""


class SettingsStore(Protocol):
    """Versioned storage of the Console settings document."""
    def read(self) -> tuple[dict[str, Any] | None, int]:
        """The stored settings (None if never saved) and their version."""

    def write(self, value: dict[str, Any]) -> int:
        """Store a new settings version and return its number."""

    def history(self) -> list[dict[str, Any]]:
        """The audit entries of earlier saves."""


# A Console user as the Users screen shows it.
class AdminUser(ImmutableSchema):
    username: str
    email: str | None = None
    status: str
    enabled: bool
    groups: tuple[str, ...]


# A persona or spoke group with the actions it grants.
class AdminGroup(ImmutableSchema):
    name: str
    kind: Literal["persona", "spoke"]
    actions: tuple[str, ...] = ()


# Groups and users of the pool; complete is false when a listing was cut short.
class AdminDirectory(ImmutableSchema):
    groups: tuple[AdminGroup, ...]
    users: tuple[AdminUser, ...]
    complete: bool


# Invite a user by email into one Console group.
class CreateUserRequest(ImmutableSchema):
    email: str = Field(min_length=6, max_length=254, pattern=_EMAIL)
    group: str = _GROUP


# The created user and whether the invitation was sent or resent.
class CreateUserResult(ImmutableSchema):
    user: AdminUser
    invitation: Literal["sent", "resent"]


# Groups to add the user to and remove the user from.
class MembershipRequest(ImmutableSchema):
    add: tuple[Annotated[str, _GROUP], ...] = Field(default=(), max_length=10)
    remove: tuple[Annotated[str, _GROUP], ...] = Field(default=(), max_length=10)


# The user after the change and whether their tokens were revoked.
class MembershipResult(ImmutableSchema):
    user: AdminUser
    tokens_revoked: bool


# Disable or enable a user, with the reason kept in the audit line.
class EnabledRequest(ImmutableSchema):
    enabled: bool
    reason: str = Field(min_length=1, max_length=500)  # kept in the audit line with the outcome


class EnabledOwnerStep(ImmutableSchema):
    """The owner step for a guarded disable or enable: the exact commands; the Console changed nothing."""
    user: AdminUser
    enabled: bool
    executor: Literal["owner"] = "owner"
    commands: tuple[str, ...]


# A sign-in provider and whether the Console implements it.
class IdentityProvider(ImmutableSchema):
    kind: str
    label: str
    status: Literal["implemented", "to be implemented"]
    pool_id: str | None = None
    region: str | None = None


# Default retention for unused records and evidence, in days.
class RetentionDefaults(ImmutableSchema):
    archive_unused_after_days: int = Field(ge=1, le=3650)
    keep_evidence_days: int = Field(ge=30, le=3650)


# Console title and accent colour.
class Branding(ImmutableSchema):
    console_title: str = Field(min_length=1, max_length=60, pattern=r"[\w .,'&()-]+")
    accent_colour: str = Field(pattern=r"#[0-9a-fA-F]{6}")


# The Console settings document the Owner edits.
class ConsoleSettings(ImmutableSchema):
    retention: RetentionDefaults
    branding: Branding


# Who saved which settings version, and when.
class SettingsAudit(ImmutableSchema):
    version: int
    actor_ref: str
    saved_at: str
    settings_digest: str


# The current settings, their version and the save history.
class SettingsView(ImmutableSchema):
    settings: ConsoleSettings | None
    version: int
    history: tuple[SettingsAudit, ...]
    profile_name: str
    # Read-only on screen: production/hardening.toml is the profile's one source.
    profile: dict[str, Any]


# New settings with the version they were edited on (optimistic concurrency).
class SaveSettingsRequest(ImmutableSchema):
    settings: ConsoleSettings
    expected_version: int = Field(ge=0)


def _digest(value: object) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _role_actions() -> dict[str, tuple[str, ...]]:
    return {str(name): tuple(str(action) for action in actions)
            for name, actions in _json_mapping("AIGP_CONSOLE_ROLE_ACTIONS").items() if isinstance(actions, list)}


class BindingPlanView(ImmutableSchema):
    """The binding change set the Controller reviews (T8.13): its digest and every value it covers (plan_digest),
    never the task token."""
    use_case_id: str
    version: int
    change_set_id: str
    digest: str
    stack_name: str
    parameters: tuple[dict[str, Any], ...]
    tags: tuple[dict[str, Any], ...]
    template_sha256: str
    changes: tuple[dict[str, Any], ...]


# Approve a use-case binding plan by its digest.
class ApproveBindingPlan(ImmutableSchema):
    digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


def provisioning_from_environment():
    """The provisioning flow's Step Functions port (T8.13), or None before its stack exists (routes answer 503)."""
    import os

    machine = os.environ.get("AIGP_PROVISIONING_STATE_MACHINE_ARN")
    if not machine:
        return None
    import boto3

    from agentic_harness.shared.aws import sdk_config
    from aigp_console_api.hookup_routes import HookupFlowPort

    config = sdk_config(connect_timeout=2, read_timeout=5, total_max_attempts=2)
    return HookupFlowPort(boto3.client("stepfunctions", region_name=machine.split(":")[3], config=config), machine)


def admin_router(directory: IdentityAdmin | None, settings: SettingsStore | None, guard=None, state=None,
                 provisioning=None, live_resources: LiveResourceProbe | None = None) -> APIRouter:
    """Routes of the Owner (platform) screens: users, groups, settings and use-case bindings."""
    router = APIRouter(tags=["Admin"])
    guard = guard or assert_managed_group

    def managed(name: str) -> bool:
        try:
            guard(name)
        except PermissionError:
            return False
        return True

    def need_directory() -> IdentityAdmin:
        if directory is None:
            raise HTTPException(503, "Identity administration is not configured for this Console.")
        return directory

    def current(principal: ConsolePrincipal, request: Request, action: str) -> str:
        """Re-resolve the caller's groups from Cognito: a token issued before a removal is refused."""
        principal.require(action)
        actor = principal.identity.subject_key
        if development_auth():
            return actor  # local development principals carry no Cognito user
        claims = _gateway_claims(request)
        username, subject = claims.get("username"), claims.get("sub")
        user = need_directory().get_user(str(username or ""))
        if not user or not user.get("enabled") or not subject or user.get("sub") != subject:
            raise HTTPException(403, "Current identity is disabled, changed or unavailable.")
        role_actions = _role_actions()
        actions = {item for group in need_directory().user_groups(str(username)) for item in role_actions.get(group, ())}
        if action not in actions:
            raise HTTPException(403, "Your group membership changed; sign in again.")
        return actor

    def guarded(*names: str) -> None:
        for name in names:
            try:
                guard(name)
            except PermissionError as error:
                raise HTTPException(403, f"The Console manages only console-* and spoke-* groups, not {name!r}.") from error

    def console_user(username: str) -> tuple[dict[str, Any] | None, list[str]]:
        found = need_directory().get_user(username)
        if found is None:
            return None, []
        try:
            groups = need_directory().user_groups(username)
        except PermissionError as error:
            raise HTTPException(403, str(error)) from error
        if not groups or not all(managed(group) for group in groups):
            raise HTTPException(403, "This user belongs to groups outside the Console and is not changed here.")
        return found, groups

    def view(user: dict[str, Any], groups: list[str]) -> AdminUser:
        return AdminUser(username=user["username"], email=user.get("email"), status=user.get("status", "not-reported"),
                         enabled=bool(user.get("enabled")), groups=tuple(sorted(groups)))

    @router.get("/v1/admin/users", response_model=AdminDirectory)
    def list_users(principal: Principal) -> AdminDirectory:
        principal.require("identity:read")
        names, complete = need_directory().list_groups()
        names = sorted(name for name in names if managed(name))[:MAX_GROUPS]
        role_actions = _role_actions()
        users: dict[str, dict[str, Any]] = {}
        for name in names:
            rows, done = need_directory().list_users(name)
            complete = complete and done
            for row in rows:
                users.setdefault(row["username"], {**row, "groups": []})["groups"].append(name)
        return AdminDirectory(
            groups=tuple(AdminGroup(name=name, kind="spoke" if name.startswith("spoke-") else "persona",
                                    actions=role_actions.get(name, ())) for name in names),
            users=tuple(view(row, row["groups"]) for row in sorted(users.values(), key=lambda row: row["username"])),
            complete=complete)

    @router.post("/v1/admin/users", response_model=CreateUserResult, status_code=201)
    def create_user(body: CreateUserRequest, principal: Principal, request: Request) -> CreateUserResult:
        guarded(body.group)
        actor = current(principal, request, "identity:manage")
        username = body.email.lower()
        existing, groups = console_user(username)
        if existing is not None and existing.get("status") != "FORCE_CHANGE_PASSWORD":
            raise HTTPException(409, "This user already signed in; assign personas and spokes instead.")
        try:
            created = need_directory().create_user(username, body.email, resend=existing is not None)
            if body.group not in groups:
                need_directory().add_to_group(username, body.group)
        except GroupNotFound as error:
            raise HTTPException(404, "The group does not exist; the Platform Controller creates spoke groups.") from error
        LOGGER.info("admin.user.created", extra={"actor_ref": actor, "group": body.group, "resend": existing is not None})
        return CreateUserResult(user=view(created, sorted({*groups, body.group})),
                                invitation="resent" if existing is not None else "sent")

    @router.put("/v1/admin/users/{username}/groups", response_model=MembershipResult)
    def change_groups(username: str, body: MembershipRequest, principal: Principal, request: Request) -> MembershipResult:
        guarded(*body.add, *body.remove)
        if set(body.add) & set(body.remove) or not (body.add or body.remove):
            raise HTTPException(422, "Name each group once, to add or to remove.")
        actor = current(principal, request, "identity:manage")
        found, _ = console_user(username)
        if found is None:
            raise HTTPException(404, "User not found.")
        try:
            for group in body.add:
                need_directory().add_to_group(username, group)
            for group in body.remove:
                need_directory().remove_from_group(username, group)
        except GroupNotFound as error:
            raise HTTPException(404, "The group does not exist; the Platform Controller creates spoke groups.") from error
        # Revocation stops refresh; the group re-resolve above refuses tokens already issued.
        need_directory().sign_out(username)
        groups = need_directory().user_groups(username)
        LOGGER.info("admin.user.groups", extra={"actor_ref": actor, "add": body.add, "remove": body.remove})
        return MembershipResult(user=view(found, [group for group in groups if managed(group)]), tokens_revoked=True)

    @router.put("/v1/admin/users/{username}/enabled", response_model=EnabledOwnerStep)
    def set_enabled(username: str, body: EnabledRequest, principal: Principal, request: Request) -> EnabledOwnerStep:
        actor = current(principal, request, "identity:manage")
        audit = {"actor_ref": actor, "target_ref": _digest(username.lower()), "enabled": body.enabled,
                 "reason": body.reason}

        def refuse(status: int, detail: str):
            LOGGER.warning("admin.user.enabled", extra={**audit, "outcome": "refused", "detail": detail})
            return HTTPException(status, detail)

        if development_auth():
            caller = {principal.identity.subject_key.lower()}
        else:
            claims = _gateway_claims(request)
            caller = {str(claims.get("username") or "").lower(), str(claims.get("sub") or "")} - {""}
        try:
            found, groups = console_user(username)
        except HTTPException as error:
            raise refuse(error.status_code, error.detail) from error
        if found is None:
            raise refuse(404, "User not found.")
        if not any(group.startswith("console-") for group in groups):
            raise refuse(403, "Only users in a console-* group are disabled or enabled here.")
        if {found["username"].lower(), str(found.get("sub") or "")} & caller:
            raise refuse(409, "You cannot disable or enable your own user.")
        if not body.enabled and SUPERUSER_GROUP in groups:
            rows, _complete = need_directory().list_users(SUPERUSER_GROUP)
            if not any(row.get("enabled") and row["username"] != found["username"] for row in rows):
                raise refuse(409, "This is the last enabled Super user; enable or add another Super user first.")
        pool = need_directory().pool()
        target = ["--region", pool["region"], "--user-pool-id", pool["pool_id"], "--username", found["username"]]
        command = lambda verb: shlex.join(["aws", "cognito-idp", verb, *target])  # noqa: E731
        # Disabling also signs the user out, so sessions already issued end too.
        commands = ((command("admin-disable-user"), command("admin-user-global-sign-out")) if not body.enabled
                    else (command("admin-enable-user"),))
        LOGGER.info("admin.user.enabled", extra={**audit, "outcome": "owner-step"})
        return EnabledOwnerStep(user=view(found, groups), enabled=body.enabled, commands=commands)

    @router.get("/v1/admin/identity-providers", response_model=tuple[IdentityProvider, ...])
    def identity_providers(principal: Principal) -> tuple[IdentityProvider, ...]:
        principal.require("identity:read")
        pool = directory.pool() if directory is not None else {}
        return tuple(IdentityProvider(kind=kind, label=label, status=status,
                                      **(pool if kind == "cognito" else {}))
                     for kind, label, status in IDENTITY_PROVIDERS)

    def settings_view() -> SettingsView:
        if settings is None:
            raise HTTPException(503, "Console settings storage is not configured for this Console.")
        value, version = settings.read()
        profile_name, profile = hardening_profile()
        return SettingsView(settings=(value or {}).get("settings"), version=version,
                            history=tuple(SettingsAudit(**item) for item in settings.history()),
                            profile_name=profile_name, profile=profile)

    @router.get("/v1/admin/settings", response_model=SettingsView)
    def read_settings(principal: Principal) -> SettingsView:
        principal.require("settings:read")
        return settings_view()

    @router.put("/v1/admin/settings", response_model=SettingsView)
    def save_settings(body: SaveSettingsRequest, principal: Principal, request: Request) -> SettingsView:
        actor = current(principal, request, "settings:manage")
        if settings is None:
            raise HTTPException(503, "Console settings storage is not configured for this Console.")
        _, version = settings.read()
        # shortcut: read-then-put, Parameter Store has no conditional put; move to a DynamoDB
        # conditional write if two Admins ever save at the same moment.
        if version != body.expected_version:
            raise HTTPException(409, "Settings changed since you opened them. Reload and save again.")
        document = body.settings.model_dump(mode="json")
        audit = {"version": version + 1, "actor_ref": actor, "saved_at": utc_now().isoformat(),
                 "settings_digest": _digest(document)}
        written = settings.write({"settings": document, "audit": audit})
        value, read_version = settings.read()
        if written != version + 1 or read_version != written or (value or {}).get("audit") != audit:
            raise HTTPException(409, "Settings read-back did not match the saved version.")
        LOGGER.info("admin.settings.saved", extra={"actor_ref": actor, "version": written})
        return settings_view()

    # The use-case registry (T8.5): an Admin prepares, a second Admin approves; no hub publish, no deploy.
    def registry():
        if state is None:
            raise HTTPException(503, "The use-case registry is not configured for this Console.")
        return state

    @router.get("/v1/admin/use-cases", response_model=tuple[UseCaseRecord, ...])
    def list_use_cases(principal: Principal) -> tuple[UseCaseRecord, ...]:
        principal.require("control:read")
        return tuple(sorted(registry().use_case_versions.values(), key=lambda item: (item.use_case.id, item.version)))

    @router.post("/v1/admin/use-cases", response_model=UseCaseRecord, status_code=201)
    def register_use_case(body: PrepareUseCase, principal: Principal, request: Request) -> UseCaseRecord:
        actor = current(principal, request, "control:draft")
        record = prepare_use_case(registry(), body, actor)
        LOGGER.info("admin.use_case.prepared", extra={"actor_ref": actor, "use_case": record.use_case.id,
                                                      "version": record.version})
        return record

    @router.post("/v1/admin/use-cases/{use_case_id}/versions/{version}/approve", response_model=UseCaseRecord)
    def approve_use_case_version(use_case_id: str, version: int, principal: Principal,
                                 request: Request) -> UseCaseRecord:
        actor = current(principal, request, "control:activate")
        record = approve_use_case(registry(), use_case_id, version, actor, principal.identity.security_domain_id)
        LOGGER.info("admin.use_case.approved", extra={"actor_ref": actor, "use_case": use_case_id, "version": version})
        start_provisioning(record, actor)
        return record

    # T8.13: an approved record version starts one provisioning execution (deterministic name per attempt, so a lost
    # response is the same run); the flow parks the binding change set and the Controller approves its exact digest.
    def start_provisioning(record: UseCaseRecord, actor: str) -> str | None:
        use_case_id, version = record.use_case.id, record.version
        if provisioning is None:
            LOGGER.warning("admin.use_case.provisioning_unconfigured", extra={"use_case": use_case_id})
            return None
        if not record.resource_prefixes:  # the use case stays on its older stacks: no binding to plan
            LOGGER.info("admin.use_case.provisioning_skipped", extra={
                "use_case": use_case_id, "version": version, "reason": "the record names no stage resource prefixes"})
            return None
        try:
            # A Standard execution name is not reusable for 90 days: an ended-unsuccessful attempt moves to the next.
            for attempt in range(1, PROVISIONING_ATTEMPTS + 1):
                name = f"uc-{use_case_id}-v{version}" + (f"-a{attempt}" if attempt > 1 else "")
                payload = {"use_case_id": use_case_id, "version": version, **({"attempt": attempt} if attempt > 1 else {})}
                arn = provisioning.start(name, payload)
                if provisioning.status(arn) not in {"FAILED", "TIMED_OUT", "ABORTED"}:
                    break
            else:
                raise HTTPException(409, f"{use_case_id}@{version}: {PROVISIONING_ATTEMPTS} provisioning attempts "
                                         "ended unsuccessfully; approve a new record version.")
        except HTTPException:
            raise
        except Exception as error:
            raise HTTPException(503, "The record is approved; the provisioning start could not be confirmed. Retry "
                                     "POST .../provision; the name makes it idempotent.") from error
        LOGGER.info("admin.use_case.provisioning_started", extra={"actor_ref": actor, "use_case": use_case_id,
                                                                  "version": version, "execution_arn": arn})
        return arn

    # Owner decision 12 Dec: the Controller deletes a dropped use case's every record version, with a reason, after
    # its teardown (host.py down / teardown-plan --use-case); never the demo use case (AIGP_CONSOLE_DEMO_USE_CASE).
    @router.post("/v1/admin/use-cases/{use_case_id}/delete", response_model=UseCaseDeletion)
    def delete_use_case_versions(use_case_id: str, body: DeleteUseCase, principal: Principal,
                                 request: Request) -> UseCaseDeletion:
        actor = current(principal, request, "control:activate")
        protected = frozenset(filter(None, [os.environ.get("AIGP_CONSOLE_DEMO_USE_CASE", "").strip()]))
        receipt = delete_use_case(registry(), use_case_id, body, actor, protected=protected, probe=live_resources)
        LOGGER.info("admin.use_case.deleted", extra={"actor_ref": actor, "use_case": use_case_id,
                                                     "versions": list(receipt.versions)})
        return receipt

    @router.post("/v1/admin/use-cases/{use_case_id}/versions/{version}/provision")
    def provision_use_case_version(use_case_id: str, version: int, principal: Principal,
                                   request: Request) -> dict[str, str | None]:
        actor = current(principal, request, "control:activate")
        head = registry().use_cases.get(use_case_id)
        if head is None or head.version != version:
            raise HTTPException(404, "No approved head at this version.")
        if provisioning is None:
            raise HTTPException(503, "The provisioning flow is not configured for this Console.")
        return {"execution_arn": start_provisioning(head, actor)}

    @router.get("/v1/admin/use-cases/{use_case_id}/binding-plan", response_model=BindingPlanView)
    def binding_plan(use_case_id: str, principal: Principal) -> BindingPlanView:
        principal.require("control:read")
        plan = registry().binding_plans.get(use_case_id)
        if plan is None:
            raise HTTPException(404, "No binding change set is waiting for this use case.")
        return BindingPlanView(**plan.model_dump(exclude={"task_token"}))

    @router.post("/v1/admin/use-cases/{use_case_id}/binding-plan/approve", response_model=BindingPlanView)
    def approve_binding_plan(use_case_id: str, body: ApproveBindingPlan, principal: Principal,
                             request: Request) -> BindingPlanView:
        actor = current(principal, request, "control:activate")
        from aigp_console_api.onboarding.provisioning_lambda import PlanRefused, approve_plan

        try:
            plan = approve_plan(registry().binding_plans, use_case_id, body.digest)
        except PlanRefused as error:
            raise HTTPException(409, str(error)) from error
        if provisioning is None:
            raise HTTPException(503, "The provisioning flow is not configured for this Console.")
        provisioning.resume(plan.task_token, {"digest": plan.digest, "approved_by": actor})
        LOGGER.info("admin.use_case.binding_plan_approved", extra={"actor_ref": actor, "use_case": use_case_id,
                                                                   "digest": plan.digest})
        return BindingPlanView(**plan.model_dump(exclude={"task_token"}))

    return router


__all__ = ["AdminDirectory", "ConsoleSettings", "EnabledOwnerStep", "EnabledRequest", "IdentityAdmin", "SettingsStore", "admin_router"]
