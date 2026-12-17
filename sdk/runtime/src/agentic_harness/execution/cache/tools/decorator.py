"""Strict cache safety wrapper for read-only tools."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from time import perf_counter
from typing import Any

from pydantic import Field, model_validator

from agentic_harness.execution.cache.contracts.models import (
    CacheClass,
    CacheKey,
    CachePolicy,
    ImmutableModel,
)
from agentic_harness.execution.cache.contracts.protocols import CacheValidationHook, accept_value
from agentic_harness.execution.cache.exact.service import ExactCache, ExactCacheResult


class ToolInvocation(ImmutableModel):
    """Content-free tool eligibility and exact cache key."""

    tool_ref: str = Field(
        min_length=1,
        max_length=160,
        pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:/@-]{0,159}$",
    )
    cache_key: CacheKey
    read_only: bool = True
    side_effecting: bool = False
    authorization_decision: bool = False
    credential_operation: bool = False

    @model_validator(mode="after")
    def _consistent_effect_flags(self) -> ToolInvocation:
        if self.side_effecting and self.read_only:
            raise ValueError("a side-effecting tool cannot be read-only")
        if self.cache_key.cache_class is not CacheClass.TOOL:
            raise ValueError("tool invocations require a tool cache key")
        return self

    @property
    def refusal_reason(self) -> str | None:
        if self.side_effecting or not self.read_only:
            return "side-effecting-tool"
        if self.authorization_decision:
            return "authorization-decision"
        if self.credential_operation:
            return "credential-operation"
        return None


class ToolResult(ImmutableModel):
    """Tool return value plus explicit cache-safety classification."""

    value: Any = None
    succeeded: bool = True
    contains_credentials: bool = False
    authorization_decision: bool = False
    safe_to_cache: bool = True

    @property
    def refusal_reason(self) -> str | None:
        if not self.succeeded:
            return "tool-failure"
        if self.contains_credentials:
            return "credential-result"
        if self.authorization_decision:
            return "authorization-result"
        if not self.safe_to_cache:
            return "unsafe-result"
        return None


class ToolExecution(ImmutableModel):
    """Tool value and cache outcome."""

    value: Any = None
    cache: ExactCacheResult


class ToolCacheDecorator:
    """Decorate read-only tool execution with strict exact caching."""

    def __init__(
        self,
        cache: ExactCache,
        policy: CachePolicy,
        *,
        validator: CacheValidationHook = accept_value,
        safety_check: Callable[[Any], bool] | None = None,
    ) -> None:
        if policy.cache_class is not CacheClass.TOOL:
            raise ValueError("tool cache policy must use CacheClass.TOOL")
        self._cache = cache
        self._policy = policy
        self._validator = validator
        self._safety_check = safety_check or (lambda _value: True)

    def execute(
        self,
        invocation: ToolInvocation,
        invoke: Callable[[], ToolResult],
    ) -> ToolExecution:
        """Execute or reuse one tool result."""
        started = perf_counter()
        refusal = invocation.refusal_reason
        if refusal is not None:
            result = invoke()
            bypass = self._cache.bypass(
                invocation.cache_key,
                result.value,
                refusal,
                started=started,
            )
            return ToolExecution(value=result.value, cache=bypass)

        captured: dict[str, ToolResult] = {}

        def load() -> Any:
            result = invoke()
            captured["result"] = result
            return result.value

        def cache_loaded(value: Any, key: CacheKey, entry: Any) -> bool:
            result = captured.get("result")
            if result is None or result.refusal_reason is not None:
                return False
            try:
                safe = bool(self._safety_check(value))
            except Exception:
                safe = False
            return safe and bool(self._validator(value, key, entry))

        cached = self._cache.get_or_load(
            invocation.cache_key,
            self._policy,
            load,
            hit_validator=self._validator,
            cache_loaded=cache_loaded,
            metadata={"tool_ref": invocation.tool_ref},
        )
        return ToolExecution(value=cached.value, cache=cached)

    def wrap(
        self,
        function: Callable[..., ToolResult],
        invocation_factory: Callable[..., ToolInvocation],
    ) -> Callable[..., ToolExecution]:
        """Return a decorator wrapper with caller-owned invocation keying."""

        @wraps(function)
        def wrapped(*args: Any, **kwargs: Any) -> ToolExecution:
            invocation = invocation_factory(*args, **kwargs)
            return self.execute(invocation, lambda: function(*args, **kwargs))

        return wrapped
