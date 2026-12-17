"""Application adoption models and progressive evidence."""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum
from importlib.util import find_spec

from pydantic import Field, model_validator

from agentic_harness.core.profiles import HarnessProfile
from agentic_harness.shared.contracts import ImmutableSchema, IntegrationStatus


class AdoptionStage(StrEnum):
    INSTALLED = "installed"
    CONFIGURED = "configured"
    WIRED = "wired"
    TESTED = "tested"
    LIVE_CERTIFIED = "live_certified"


_STAGES = tuple(AdoptionStage)
_STAGE_INDEX = {stage: index for index, stage in enumerate(_STAGES)}


class CapabilityAdoption(ImmutableSchema):
    """Progressive, cumulative evidence for one selected capability."""

    capability: str = Field(min_length=1)
    installed: bool = False
    configured: bool = False
    wired: bool = False
    tested: bool = False
    live_certified: bool = False

    @model_validator(mode="after")
    def _validate_progression(self) -> CapabilityAdoption:
        stages = (
            self.installed,
            self.configured,
            self.wired,
            self.tested,
            self.live_certified,
        )
        if any(current and not previous for previous, current in zip(stages, stages[1:])):
            raise ValueError("AIGP adoption stages must be cumulative")
        return self

    @property
    def stage(self) -> AdoptionStage | None:
        enabled = (
            self.installed,
            self.configured,
            self.wired,
            self.tested,
            self.live_certified,
        )
        return next(
            (stage for stage, active in zip(reversed(_STAGES), reversed(enabled)) if active),
            None,
        )

    def at_least(self, stage: AdoptionStage) -> bool:
        current = self.stage
        return current is not None and _STAGE_INDEX[current] >= _STAGE_INDEX[stage]

    @classmethod
    def through(cls, capability: str, stage: AdoptionStage) -> CapabilityAdoption:
        reached = _STAGE_INDEX[stage]
        values = {candidate.value: index <= reached for index, candidate in enumerate(_STAGES)}
        return cls(capability=capability, **values)

    def manifest(self) -> dict[str, bool | str | None]:
        return {
            "stage": self.stage.value if self.stage is not None else None,
            "installed": self.installed,
            "configured": self.configured,
            "wired": self.wired,
            "tested": self.tested,
            "live_certified": self.live_certified,
        }


class HarnessApplication(ImmutableSchema):
    """A consuming application and the exact AIGP profile it adopts."""

    application: str = Field(min_length=1)
    profile: HarnessProfile

    def unavailable_imports(self) -> tuple[str, ...]:
        return tuple(
            capability.import_name
            for capability in self.profile.capabilities
            if find_spec(capability.import_name) is None
        )

    def require_ready(self) -> None:
        unavailable = self.unavailable_imports()
        if unavailable:
            raise RuntimeError(
                "AIGP profile is not fully installed; missing imports: " + ", ".join(unavailable)
            )

    def manifest(self) -> dict[str, object]:
        return {
            "application": self.application,
            "profile": self.profile.name,
            "capabilities": list(self.profile.capability_names),
        }

    def manifest_v2(
        self,
        *,
        adoptions: Iterable[CapabilityAdoption] = (),
        integrations: Iterable[IntegrationStatus] = (),
    ) -> dict[str, object]:
        provided: dict[str, CapabilityAdoption] = {}
        selected = set(self.profile.capability_names)
        for adoption in adoptions:
            if adoption.capability not in selected:
                raise ValueError(
                    f"Adoption evidence references unselected capability: {adoption.capability}"
                )
            if adoption.capability in provided:
                raise ValueError(
                    f"Duplicate adoption evidence for capability: {adoption.capability}"
                )
            provided[adoption.capability] = adoption
        unavailable = set(self.unavailable_imports())
        normalized = tuple(
            provided.get(
                capability.name,
                CapabilityAdoption(
                    capability=capability.name,
                    installed=capability.import_name not in unavailable,
                ),
            )
            for capability in self.profile.capabilities
        )
        statuses = tuple(sorted(integrations, key=lambda item: item.key))
        missing = tuple(status for status in statuses if status.required and not status.registered)
        stage_counts = {
            stage.value: sum(adoption.at_least(stage) for adoption in normalized)
            for stage in AdoptionStage
        }
        return {
            "contract": "agentic.harness.adoption@v2",
            "application": self.application,
            "profile": self.profile.name,
            "capabilities": [
                {
                    "name": capability.name,
                    "domain": capability.domain.value,
                    "required": capability.required,
                    "adoption": adoption.manifest(),
                }
                for capability, adoption in zip(self.profile.capabilities, normalized)
            ],
            "integrations": [status.manifest() for status in statuses],
            "summary": {
                "capability_count": len(normalized),
                "stage_counts": stage_counts,
                "missing_required_integrations": len(missing),
                "ready": all(adoption.wired for adoption in normalized) and not missing,
                "live_certified": all(adoption.live_certified for adoption in normalized)
                and not missing,
            },
        }
