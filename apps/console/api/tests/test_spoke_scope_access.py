"""CTL-2: a Controller holding the hub scope reads its spoke's scope; no other scope inherits (live r2-a 2026-12-10)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentic_harness.shared.identity import PrincipalIdentity, PrincipalType
from aigp_console_api.auth import ConsolePrincipal
from aigp_console_api.contracts import ScopeRef, ScopeType
from aigp_console_api.scope_access import scope_access
from aigp_console_api.spokes import SpokeRecord


def test_hub_grant_covers_its_recorded_spoke_scope_only(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "oidc")
    identity = PrincipalIdentity(principal_type=PrincipalType.HUMAN, subject_key="actor:admin",
                                 identity_provider="local", security_domain_id="domain:np")
    domain = identity.security_domain_id

    def scope(ref, parent=None):
        return ScopeRef(scope_type=ScopeType.ORGANISATION, safe_ref=ref, display_name=ref, parent_ref=parent,
                        security_domain_ref=domain)

    spoke = SpokeRecord(spoke_id="probe", display_name="probe", scope_ref="spoke:probe", hub_scope_ref="hub:np",
                        owner_ref="user:o", saga_ref="saga:1", created_by_ref="actor:admin",
                        created_at=datetime(2026, 11, 19, tzinfo=UTC))
    state = SimpleNamespace(scopes={"hub:np": scope("hub:np"), "spoke:probe": scope("spoke:probe", "hub:np"),
                                    "spoke:other": scope("spoke:other", "hub:np")},
                            spokes={"probe": spoke})
    access = scope_access(state, onboarding=None)
    admin = ConsolePrincipal(identity=identity, actions=frozenset({"control:read"}), scope_refs=frozenset({"hub:np"}),
                             action_scope_refs={"control:read": frozenset({"hub:np"})})
    access.authorize_scope(admin, "control:read", "spoke:probe")
    with pytest.raises(HTTPException) as unrecorded:  # a scope that only names the hub as parent is no spoke
        access.authorize_scope(admin, "control:read", "spoke:other")
    assert unrecorded.value.status_code == 403
    other = ConsolePrincipal(identity=identity, actions=frozenset({"control:read"}),
                             scope_refs=frozenset({"hub:other"}))
    with pytest.raises(HTTPException) as denied:
        access.authorize_scope(other, "control:read", "spoke:probe")
    assert denied.value.detail["code"] == "scope_denied"
