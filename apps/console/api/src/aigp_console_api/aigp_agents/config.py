"""Typed agent and model-profile configuration, loaded from the TOML files beside this module."""
from __future__ import annotations

import tomllib
from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema

ROOT = Path(__file__).parent
Name = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
# Calls per answer for each tool other than read_records; read_records gets one per readable table plus one
# keyed follow-up (a read answers "result too large; read one key"). See AgentConfig.max_tool_calls.
TOOL_CALLS = {"devops_recommendations": 1, "search_registry": 3}


# A versioned system prompt.
class PromptConfig(ImmutableSchema):
    version: str = Field(pattern=r"^[a-z][a-z0-9_]*@[1-9][0-9]*$")
    system: str = Field(min_length=1, max_length=8000)


class AgentConfig(ImmutableSchema):
    """One AIGP agent as data. A stub carries only its identity and owner package."""

    agent_id: str = Name
    title: str = Field(min_length=1, max_length=80)
    status: Literal["stub", "active"]
    owner_package: str = Field(pattern=r"^[A-Z]+-[0-9]+$")
    model_profile: str | None = None
    personas: tuple[str, ...] = ()
    triggers: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    max_tokens: int | None = Field(default=None, ge=1, le=8000)  # None: the model profile's max_tokens
    read_tables: tuple[str, ...] = ()
    never: tuple[str, ...] = ()
    docs_pack: bool = False  # answer from the AIGP docs pack and code map (knowledge.py), in the same single call
    prompt: PromptConfig | None = None

    @model_validator(mode="after")
    def active_is_complete(self) -> AgentConfig:
        """An active agent needs a model profile, personas, never-rules and a prompt."""
        if self.status == "active" and not (self.model_profile and self.personas and self.never and self.prompt):
            raise ValueError(f"Active agent {self.agent_id} needs model_profile, personas, never and prompt")
        if self.status == "stub" and (self.tools or self.prompt or self.docs_pack):
            raise ValueError(f"Stub agent {self.agent_id} cannot declare tools, a prompt or a docs pack")
        if unknown := set(self.tools) - {"read_records", *TOOL_CALLS}:
            raise ValueError(f"Agent {self.agent_id} names tools with no call budget: {sorted(unknown)}")
        if ("read_records" in self.tools) != bool(self.read_tables):
            raise ValueError(f"Agent {self.agent_id} needs read_tables exactly when it has read_records")
        return self

    @property
    def max_tool_calls(self) -> int:
        """Tool budget derived from the tools and readable tables, never a second number in the TOML.

        np r6-a (2026-12-14): a hand-set budget of 5 refused policy_drafting's sixth read (502).
        """
        reads = len(self.read_tables) + 1 if "read_records" in self.tools else 0
        return reads + sum(TOOL_CALLS.get(name, 0) for name in self.tools)


# Model IDs and inference limits of a helper agent.
class ModelProfile(ImmutableSchema):
    primary: str = Field(min_length=1, max_length=256)
    fallback: str | None = Field(default=None, min_length=1, max_length=256)
    max_tokens: int = Field(ge=1, le=8000)
    temperature: float | None = Field(default=None, ge=0, le=1)  # None: not sent (see model_profiles.toml)
    fallback_on: frozenset[str] = frozenset()

    @model_validator(mode="after")
    def _never_after_a_guardrail_block(self) -> ModelProfile:
        if any("guardrail" in code.lower() for code in self.fallback_on):
            raise ValueError("A Guardrail block never moves the call to the fallback model (rule R4)")
        return self


@cache
def load_agent(agent_id: str) -> AgentConfig:
    """Load and validate one agent's TOML configuration."""
    path = ROOT / "agents" / f"{agent_id}.toml"
    if not path.is_file():
        raise KeyError(f"Unknown AIGP agent {agent_id!r}")
    config = AgentConfig.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
    if config.agent_id != agent_id:
        raise ValueError(f"{path.name} declares agent_id {config.agent_id!r}")
    return config


@cache
def load_profile(name: str) -> ModelProfile:
    """Load one named model profile."""
    profiles = tomllib.loads((ROOT / "model_profiles.toml").read_text(encoding="utf-8"))["profiles"]
    if name not in profiles:
        raise KeyError(f"Unknown model profile {name!r}")
    return ModelProfile.model_validate(profiles[name])


def agent_ids() -> tuple[str, ...]:
    """IDs of every configured agent."""
    return tuple(sorted(path.stem for path in (ROOT / "agents").glob("*.toml")))
