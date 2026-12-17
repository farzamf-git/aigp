"""Read the five budget levels of a hub or spoke bundle (CTL-7, gap 46).

Budget rules are set through the bundle (CTL-2 spokes, the hub activation);
this route shows them per level with the one action each breach maps to.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.budgets import budget_view

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]


class BudgetLevelView(ImmutableSchema):
    level: str
    scope_ref: str | None = None
    limit_usd: str | None = None
    breach_action: str | None = None
    maps_to: str | None = None


class BudgetView(ImmutableSchema):
    scope_ref: str = Field(min_length=1, max_length=512)
    head_version: int = Field(ge=1)
    levels: tuple[BudgetLevelView, ...]


def budget_router(state, authorize_scope, publisher) -> APIRouter:
    router = APIRouter(tags=["Budgets"])

    @router.get("/v1/control/budgets", response_model=BudgetView)
    def budgets(principal: Principal, scope_ref: str = Query(..., min_length=1, max_length=512)):
        authorize_scope(principal, "control:read", scope_ref)
        head = state.control_bundle_heads.get(scope_ref)
        if head is None or publisher is None:
            raise HTTPException(404, "This scope has no published control bundle.")
        bundle, _catalog = publisher.read_pair(head)
        return BudgetView(scope_ref=scope_ref, head_version=head.version, levels=budget_view(bundle.budgets))

    return router


__all__ = ["BudgetView", "budget_router"]
