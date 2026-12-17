"""Hub and spoke Bedrock Guardrails as bundle fields (CTL-9, rules v12 and v21).

Control defines Guardrails at the hub; a spoke may only add (its own
Guardrails, or turning them on). Each change publishes the next signed bundle
head in one ``commit_records`` with the governance fence. A hub change is
checked against every spoke already published, so no spoke is left in breach.
The outbox resolves each client's Guardrails into the Gateway version head,
and Execution (EXE-2) applies them on every model route. Guardrails and their
numbered versions are created natively (``CreateGuardrail``,
``CreateGuardrailVersion``); this route only pins them, and ``DRAFT`` is
refused by the bundle schema.
"""

from __future__ import annotations

import os
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, ValidationError

from agentic_harness.core.bundle_guardrails import (
    MAX_ROUTE_GUARDRAILS,
    GuardrailSettings,
    resolve_guardrails,
)
from agentic_harness.core.control_bundle import GuardrailRef
from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.control_bundles import hub_switch

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]
_SCOPE = Field(min_length=1, max_length=512)


class PublishGuardrails(ImmutableSchema):
    scope_ref: str = _SCOPE
    expected_head_version: int = Field(ge=1)
    guardrails: tuple[GuardrailRef, ...] = Field(default=(), max_length=MAX_ROUTE_GUARDRAILS)
    enabled: bool | None = None  # None: keep the hub head's switch at the hub, the hub's value at a spoke


class GuardrailView(ImmutableSchema):
    scope_ref: str = _SCOPE
    head_version: int = Field(ge=1)
    guardrails_default: Literal["on", "off"]  # the hub head's switch (T10.4: the Console button owns it)
    settings: GuardrailSettings
    # What every model route of this scope applies, hub first; None while Guardrails are off.
    applied: tuple[GuardrailRef, ...] | None = None


def guardrail_service_from_environment(state, environ=None) -> GuardrailService:
    from aigp_console_api.control_bundles import publisher_from_environment

    environ = os.environ if environ is None else environ
    # ``AIGP_GUARDRAILS`` is the hub scope ref; unset leaves the routes refusing with 503. On or off is on the head.
    hub = environ.get("AIGP_GUARDRAILS", "")
    from aigp_console_api.use_case_registry import RecordReader

    return GuardrailService(state, publisher=publisher_from_environment(environ, record_keys=RecordReader(state).key_arns),
                            hub_scope_ref=hub.strip() or None)


class GuardrailService:
    def __init__(self, state, *, publisher, hub_scope_ref: str | None) -> None:
        self._state, self._publisher, self._hub = state, publisher, hub_scope_ref

    def _ready(self) -> str:
        if self._publisher is None or self._hub is None:
            raise HTTPException(503, "No bundle publisher or hub scope is configured.")
        return self._hub

    def _settings(self, scope_ref: str) -> GuardrailSettings | None:
        head = self._state.control_bundle_heads.get(scope_ref)
        return head.guardrails if head else None

    def _applied(self, scope_ref: str, settings: GuardrailSettings, hub: GuardrailSettings | None = None):
        hub_ref = self._ready()
        if scope_ref == hub_ref:
            return resolve_guardrails(settings, default=hub_switch(settings))
        hub = hub or self._settings(hub_ref) or GuardrailSettings()
        return resolve_guardrails(hub, settings, default=hub_switch(hub))

    def view(self, scope_ref: str) -> GuardrailView:
        hub_ref = self._ready()
        head = self._state.control_bundle_heads.get(scope_ref)
        if head is None:
            raise HTTPException(404, "This scope has no published control bundle.")
        try:
            switch = hub_switch(head.guardrails if scope_ref == hub_ref else self._settings(hub_ref) or GuardrailSettings())
            applied = self._applied(scope_ref, head.guardrails)
        except ValueError as error:  # GuardrailSwitchUnset: refused, never defaulted
            raise HTTPException(409, str(error)) from error
        return GuardrailView(scope_ref=scope_ref, head_version=head.version, guardrails_default=switch,
                             settings=head.guardrails, applied=applied)

    def publish(self, request: PublishGuardrails) -> GuardrailView:
        hub_ref = self._ready()
        with self._state.lock:
            head = self._state.control_bundle_heads.get(request.scope_ref)
            if head is None:
                raise HTTPException(409, "Enforce a Control profile for this scope before publishing Guardrails.")
            if head.version != request.expected_head_version:
                raise HTTPException(409, "The bundle head moved. Reload and retry.")
            try:
                keep = head.guardrails.enabled if request.scope_ref == hub_ref else None  # the hub keeps its switch
                settings = GuardrailSettings(guardrails=request.guardrails,
                                             enabled=keep if request.enabled is None else request.enabled)
            except ValidationError as error:
                raise HTTPException(422, str(error)) from error
            try:
                self._applied(request.scope_ref, settings)
                if request.scope_ref == hub_ref:  # a hub change must leave every published spoke valid
                    for scope_ref, spoke in self._state.control_bundle_heads.items():
                        if scope_ref != hub_ref:
                            self._applied(scope_ref, spoke.guardrails, hub=settings)
            except ValueError as error:
                raise HTTPException(409, str(error)) from error
            from aigp_console_api.enterprise import (
                assert_control_change_available,
                governance_fence_record,
            )
            from aigp_console_api.work import commit_records

            assert_control_change_available(self._state, request.scope_ref)
            activation = self._state.activations[request.scope_ref]
            record = self._publisher.head_record(
                self._state, manifest=self._state.profiles[activation.profile_ref],
                activation_version=activation.version, guardrails=settings)
            commit_records(self._state, (governance_fence_record(self._state, request.scope_ref), record))
            return self.view(request.scope_ref)


def guardrail_router(authorize_scope, service: GuardrailService) -> APIRouter:
    router = APIRouter(tags=["Guardrails"])

    @router.get("/v1/control/guardrails", response_model=GuardrailView)
    def read_guardrails(principal: Principal, scope_ref: str = Query(..., min_length=1, max_length=512)):
        authorize_scope(principal, "control:read", scope_ref)
        return service.view(scope_ref)

    @router.post("/v1/control/guardrails", response_model=GuardrailView)
    def publish_guardrails(request: PublishGuardrails, principal: Principal):
        authorize_scope(principal, "control:activate", request.scope_ref)
        return service.publish(request)

    return router


__all__ = [
    "GuardrailService",
    "GuardrailView",
    "PublishGuardrails",
    "guardrail_router",
    "guardrail_service_from_environment",
]
