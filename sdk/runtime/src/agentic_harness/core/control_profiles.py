"""Provider-neutral composition contracts for versioned platform controls."""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class ControlMode(StrEnum):
    """Enforcement posture selected by the owning capability profiles."""

    LOG_ONLY = "log_only"
    CANARY = "canary"
    ENFORCE = "enforce"


class ControlProfileManifest(ImmutableSchema):
    """References the controls that govern one scope without copying their rules."""

    schema_version: str = "1.0"
    profile_id: str = Field(min_length=1, max_length=256)
    version: int = Field(ge=1)
    scope_ref: str = Field(min_length=1, max_length=512)
    parent_profile_refs: tuple[str, ...] = ()
    identity_profile_ref: str | None = None
    policy_profile_refs: tuple[str, ...] = ()
    contract_profile_refs: tuple[str, ...] = ()
    guardrail_profile_refs: tuple[str, ...] = ()
    context_profile_ref: str | None = None
    rate_limit_profile_refs: tuple[str, ...] = ()
    finops_profile_ref: str | None = None
    hitl_profile_ref: str | None = None
    observability_profile_ref: str | None = None
    health_profile_ref: str | None = None
    ci_profile_ref: str | None = None
    cd_profile_ref: str | None = None
    deployment_profile_ref: str | None = None
    # Control-owned mandatory evaluations; empty means off (the demo default).
    evaluation_profile_refs: tuple[str, ...] = ()
    mode: ControlMode = ControlMode.ENFORCE

    @model_validator(mode="after")
    def validate_references(self) -> ControlProfileManifest:
        collections = (
            self.parent_profile_refs,
            self.policy_profile_refs,
            self.contract_profile_refs,
            self.guardrail_profile_refs,
            self.rate_limit_profile_refs,
            self.evaluation_profile_refs,
        )
        if any(len(items) != len(set(items)) for items in collections):
            raise ValueError("control profile references must be unique within each field")
        if self.ref in self.parent_profile_refs:
            raise ValueError("a control profile cannot inherit from itself")
        return self

    @property
    def ref(self) -> str:
        return f"{self.profile_id}@{self.version}"

    @property
    def digest(self) -> str:
        payload = self.model_dump(mode="json")
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


__all__ = ["ControlMode", "ControlProfileManifest"]
