"""Health, scopes and session routes."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api import (
    enterprise,
)
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.contracts import (
    AllocatedScopeRef,
    ConsoleSession,
    ScopeRef,
)
from aigp_console_api.demo_mode import hardening_mode

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]


# The health check answer.
class ServiceHealth(ImmutableSchema):
    status: Literal["ok"]



def session_router(state, onboarding, access) -> APIRouter:
    """Routes of the health check, scopes and session."""
    permitted_scope = access.permitted_scope
    router = APIRouter()

    @router.get("/healthz", response_model=ServiceHealth)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/v1/scopes", response_model=list[ScopeRef | AllocatedScopeRef])
    def list_scopes(principal: Principal) -> list[ScopeRef | AllocatedScopeRef]:
        actions = [action for action in ("control:read", "build:read", "fleet:read", "execute:read",
                                        "onboarding:read", "temporal:read", "contracts:read", "configuration:read",
                                        "marketplace:read")
                   if action in principal.actions or "*" in principal.actions]
        if not actions:
            if "onboarding:allocate" in principal.actions:
                for organisation_ref in principal.scope_refs:
                    if not organisation_ref.startswith("organisation:"):
                        continue
                    try:
                        principal.require("onboarding:allocate", organisation_ref)
                    except HTTPException as error:
                        if error.status_code != 403:
                            raise
                    else:
                        # An allocator does not need a pre-existing application.
                        # Allocation authority never becomes application read.
                        return []
            if principal.actions & {"identity:read", "settings:read"}:
                # The Admin persona's workspaces (users, personas, settings) are unscoped: it loads
                # an empty scope list, and identity or settings authority never becomes application read.
                return []
            principal.require("control:read")
        existing = [
            item
            for item in state.scopes.values()
            if any(permitted_scope(principal, action, item.safe_ref) for action in actions)
        ]
        # Allocated scopes are projected only after their exact trusted grant;
        # there is no global onboarding-table scan or implicit role inheritance.
        from aigp_console_api.contracts import ScopeType
        from aigp_console_api.onboarding_contracts import EnvironmentBinding
        known = {item.safe_ref for item in existing}
        for scope_ref in principal.scope_refs:
            if scope_ref == "*" or scope_ref in known:
                continue
            permitted = False
            for action in actions:
                try:
                    principal.require(action, scope_ref)
                except HTTPException as error:
                    if error.status_code != 403:
                        raise
                else:
                    permitted = True
                    break
            if not permitted:
                continue
            for binding in onboarding.repository.list(scope_ref, "binding", EnvironmentBinding, limit=2):
                if (binding.security_domain_ref is not None
                        and binding.security_domain_ref != principal.identity.security_domain_id):
                    continue
                existing.append(AllocatedScopeRef(
                    scope_type=ScopeType.APPLICATION, safe_ref=binding.scope_ref,
                    display_name=(binding.workspace_metadata.display_name
                                  if binding.workspace_metadata else binding.application_ref),
                    security_domain_ref=binding.security_domain_ref or principal.identity.security_domain_id,
                    environment=binding.environment,
                    application_ref=binding.application_ref, environment_ref=binding.environment,
                ))
                known.add(binding.scope_ref)
        return existing

    @router.get("/v1/session", response_model=ConsoleSession)
    def session(principal: Principal):
        roles, sections = enterprise.session_visibility(principal.actions)
        return {"subject": principal.identity.subject_key, "actions": sorted(principal.actions),
                "scope_refs": sorted(principal.scope_refs),
                "action_scope_refs": {action: sorted(scopes) for action, scopes in principal.action_scope_refs.items()}
                if principal.action_scope_refs is not None else None,
                "console_roles": roles, "visible_sections": sections, "hardening_profile": hardening_mode()}

    return router
