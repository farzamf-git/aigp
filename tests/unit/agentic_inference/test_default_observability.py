"""agentic_harness.execution.inference default observability seams (agentic_harness.shared.observability-backed).

When no observability seams are injected, ``route_converse`` should fall back to
the library defaults and emit a span, an event, and a token counter through
``agentic_harness.shared.observability`` — without the caller wiring anything. Injected seams
must still win over the defaults.
"""

from __future__ import annotations

import pytest

from agentic_harness.execution.inference import observability as obsmod
from agentic_harness.execution.inference import route_converse
from agentic_harness.shared.observability import InMemoryTelemetryRecorder, instrumentation


class _FakeBedrock:
    def __init__(self, usage: dict | None = None) -> None:
        self._usage = usage or {"inputTokens": 4, "outputTokens": 6, "totalTokens": 10}

    def converse(self, **kwargs):
        return {"ok": True, "usage": self._usage}


@pytest.fixture
def recorder(monkeypatch):
    """Route the library default instrumentation to an in-memory recorder."""
    rec = InMemoryTelemetryRecorder()
    monkeypatch.setattr(
        obsmod,
        "_instrumentation",
        lambda: instrumentation("agentic_harness.execution.inference", recorder=rec),
    )
    return rec


class TestDefaultObservability:
    def test_defaults_emit_span_event_and_token_counter(self, recorder):
        result = route_converse({"messages": []}, bedrock_client=_FakeBedrock(), model_id="claude")
        assert result["ok"] is True

        kinds = {str(r.kind) for r in recorder.records}
        # An event (route decision), a token counter, and the operation span.
        assert any(k.endswith("event") for k in kinds)
        assert any(k.endswith("span") for k in kinds)

        counters = recorder.by_kind("counter")
        assert len(counters) == 1
        counter = counters[0]
        assert counter.value == 10
        assert counter.attributes.get("model") == "claude"
        assert counter.attributes.get("route") == "direct"

    def test_injected_seams_win_over_defaults(self, recorder):
        seen: list[tuple] = []

        def my_on_token_metric(result, *, model, route):
            seen.append(("token", model, route))

        def my_on_event(name, **fields):
            seen.append(("event", name))

        route_converse(
            {"messages": []},
            bedrock_client=_FakeBedrock(),
            model_id="claude",
            on_event=my_on_event,
            on_token_metric=my_on_token_metric,
        )

        # The injected hooks fired …
        assert ("token", "claude", "direct") in seen
        assert any(entry[0] == "event" for entry in seen)
        # … and the default token counter did NOT (injection overrides default).
        assert recorder.by_kind("counter") == []

    def test_token_counter_reflects_usage(self, recorder):
        route_converse(
            {"messages": []},
            bedrock_client=_FakeBedrock({"totalTokens": 42}),
            model_id="nova",
        )
        counters = recorder.by_kind("counter")
        assert counters and counters[0].value == 42

    def test_cache_token_counters_reflect_provider_usage(self, recorder):
        route_converse(
            {"messages": []},
            bedrock_client=_FakeBedrock(
                {
                    "inputTokens": 4,
                    "outputTokens": 6,
                    "totalTokens": 40,
                    "cacheReadInputTokens": 20,
                    "cacheWriteInputTokens": 10,
                }
            ),
            model_id="claude",
        )

        counters = {counter.name: counter.value for counter in recorder.by_kind("counter")}
        assert counters == {
            "agentic.inference.llm.tokens": 40,
            "agentic.inference.llm.cache_read_tokens": 20,
            "agentic.inference.llm.cache_write_tokens": 10,
        }

    def test_span_exit_failure_does_not_replace_caller_error(self, monkeypatch):
        class _BrokenSpan:
            def __enter__(self):
                return object()

            def __exit__(self, *_args):
                raise RuntimeError("telemetry exit failed")

        class _Instrumentation:
            def span(self, *_args, **_kwargs):
                return _BrokenSpan()

        monkeypatch.setattr(obsmod, "_instrumentation", lambda: _Instrumentation())

        with pytest.raises(ValueError, match="model invocation failed"):
            with obsmod.default_span("inference.test"):
                raise ValueError("model invocation failed")
