from __future__ import annotations

from agentic_harness.execution.cache import (
    CacheClass,
    CacheKeyFactory,
    CachePolicy,
    CacheScope,
    CacheStatus,
    ExactCache,
    InMemoryCacheBackend,
    ToolCacheDecorator,
    ToolInvocation,
    ToolResult,
)

SECRET = b"e" * 32


def invocation(**updates) -> ToolInvocation:
    key = CacheKeyFactory(SECRET).build(
        cache_class=CacheClass.TOOL,
        scope=CacheScope.public("public-tools"),
        material={"tool": "rates", "args": {"term": 30}},
    )
    values = {"tool_ref": "rates/v1", "cache_key": key}
    values.update(updates)
    return ToolInvocation(**values)


def decorator(**kwargs) -> ToolCacheDecorator:
    return ToolCacheDecorator(
        ExactCache(InMemoryCacheBackend()),
        CachePolicy(cache_class=CacheClass.TOOL, ttl_seconds=60),
        **kwargs,
    )


def test_read_only_successful_tool_is_cached() -> None:
    tools = decorator()
    calls = 0

    def invoke():
        nonlocal calls
        calls += 1
        return ToolResult(value={"rate": 4.5})

    first = tools.execute(invocation(), invoke)
    second = tools.execute(invocation(), invoke)
    assert first.cache.outcome.status is CacheStatus.WRITE
    assert second.cache.outcome.status is CacheStatus.HIT
    assert second.value == {"rate": 4.5}
    assert calls == 1


def test_side_effect_authorization_and_credential_operations_bypass() -> None:
    tools = decorator()
    cases = (
        invocation(read_only=False, side_effecting=True),
        invocation(authorization_decision=True),
        invocation(credential_operation=True),
    )
    reasons = (
        "side-effecting-tool",
        "authorization-decision",
        "credential-operation",
    )
    for case, reason in zip(cases, reasons, strict=True):
        result = tools.execute(case, lambda: ToolResult(value="source"))
        assert result.cache.outcome.status is CacheStatus.BYPASS
        assert result.cache.outcome.reason == reason


def test_failures_credentials_auth_results_and_unsafe_values_are_not_cached() -> None:
    cases = (
        (ToolResult(value="failed", succeeded=False), "loaded-value-rejected"),
        (ToolResult(value="token", contains_credentials=True), "loaded-value-rejected"),
        (ToolResult(value="allow", authorization_decision=True), "loaded-value-rejected"),
        (ToolResult(value="unsafe", safe_to_cache=False), "loaded-value-rejected"),
    )
    for tool_result, reason in cases:
        tools = decorator()
        first = tools.execute(invocation(), lambda: tool_result)
        second = tools.execute(invocation(), lambda: tool_result)
        assert first.cache.outcome.reason == reason
        assert second.cache.outcome.status is CacheStatus.BYPASS

    safety = decorator(safety_check=lambda _value: False)
    result = safety.execute(invocation(), lambda: ToolResult(value={"secret": "redacted"}))
    assert result.cache.outcome.reason == "loaded-value-rejected"


def test_wrap_uses_caller_owned_invocation_factory() -> None:
    tools = decorator()
    calls = 0

    def tool(term: int) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult(value={"term": term})

    wrapped = tools.wrap(tool, lambda _term: invocation())
    assert wrapped(30).value == {"term": 30}
    assert wrapped(30).cache.outcome.status is CacheStatus.HIT
    assert calls == 1
