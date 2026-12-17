"""DR16 conversation view: GET /v1/observe/conversations/{session_id}, two Logs Insights queries against a fake."""
import json

from fastapi.testclient import TestClient

from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api.main import create_app
from aigp_console_api.providers.aws import conversations
from aigp_console_api.state import ConsoleState

HEADERS = {"X-AIGP-Subject": "observer:one", "X-AIGP-Actions": "*", "X-AIGP-Scopes": "*"}
PREFIXES = ("aws/spans", "/aws/bedrock-agentcore/runtimes/", "/aws/lambda/aigp-np-gw-interceptors-")
TRACE = "0af7651916cd43dd8448eb211c80319c"


def row(**cells):
    """One Logs Insights result row from field/value pairs."""
    return [{"field": field, "value": value} for field, value in cells.items()]


@shaped("logs")
class FakeLogs:
    """Fake CloudWatch Logs Insights client that answers one conversation trace."""
    def __init__(self):
        self.queries = []

    def start_query(self, **request):
        """Record the query string and return a sequential query ID."""
        self.queries.append(request["queryString"])
        return {"queryId": f"q{len(self.queries)}"}

    def get_query_results(self, queryId):  # noqa: N803
        """Return the canned results for the trace or its joined events."""
        if queryId == "q1":
            return {"status": "Complete", "results": [row(traceId=TRACE, **{"count(*)": "3"})]}
        join = {"event": "aigp.call", "trace_id": TRACE, "session.id": "s-1", "reserved_usd": "0.02",
                "settled_usd": 0.01}
        return {"status": "Complete", "results": [
            row(**{"@timestamp": "2026-11-14 10:00:00.000", "@log": "111122223333:aws/spans",
                   "@message": json.dumps({"traceId": TRACE, "name": "AgentCore.Gateway.InvokeTool"})}),
            row(**{"@timestamp": "2026-11-14 10:00:01.000", "@log": "111122223333:/aws/lambda/aigp-np-gw-interceptors-request",
                   "@message": json.dumps(join)})]}


def test_the_conversation_view_joins_the_session_traces_in_time_order_with_cost(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    monkeypatch.setenv("AIGP_CONSOLE_SOURCE_REVISION", "commit:test")
    fake = FakeLogs()
    monkeypatch.setattr(conversations, "conversations_from_environment",
                        lambda: conversations.LogsInsightsConversations(prefixes=PREFIXES, client=fake))
    http = TestClient(create_app(ConsoleState()))
    view = http.get("/v1/observe/conversations/s-1", headers=HEADERS).json()
    assert "`attributes.session.id` = 's-1'" in fake.queries[0] and f"traceId in ['{TRACE}']" in fake.queries[1]
    assert view["trace_ids"] == [TRACE] and [hop["source"] for hop in view["hops"]] == ["span", "interceptor"]
    assert float(view["hops"][1]["cost_usd"]) == 0.03 and float(view["cost_usd"]) == 0.03
    assert http.get("/v1/observe/conversations/s-1'", headers=HEADERS).status_code == 422  # no query injection
    assert http.get("/v1/observe/conversations/s-1", headers={**HEADERS, "X-AIGP-Actions": "build:read"}).status_code == 403


def test_the_response_join_line_adds_its_settled_amount_to_the_cost():
    """#490: aigp.call.response carries settled_amount (no *_usd field); it counts toward the conversation cost."""
    from decimal import Decimal

    assert conversations._cost({"event": "aigp.call.response", "settled_amount": "0.004"}) == Decimal("0.004")
    assert conversations._cost({"event": "aigp.call.response", "settled_amount": "n/a"}) is None
    assert conversations._cost({"event": "other", "settled_amount": "0.004"}) is None


def test_more_than_five_prefixes_run_one_query_per_five_and_merge_in_time_order():
    """15 Nov: /aigp/ (the use cases' tool logs) made six prefixes; Logs Insights takes five per query."""
    six = ("aws/spans", "/aws/bedrock-agentcore/runtimes/", "/aws/lambda/", "/aws/bedrock/aigp-np-",
           "/aws/vendedlogs/bedrock-agentcore/", conversations.AIGP_LOG_PREFIX)

    class Logs(FakeLogs):
        def get_query_results(self, queryId):  # noqa: N803
            if queryId == "q1":
                return {"status": "Complete", "results": [row(traceId=TRACE)]}
            stamp, group = (("10:00:02", "/aigp/use-case/probe/search-docs") if queryId == "q3"
                            else ("10:00:01", "/aws/lambda/aigp-np-gw-interceptors-request"))
            return {"status": "Complete", "results": [row(**{"@timestamp": f"2026-11-14 {stamp}.000",
                                                              "@log": f"1:{group}", "@message": json.dumps({"trace_id": TRACE})})]}

    fake = Logs()
    view = conversations.LogsInsightsConversations(prefixes=six, client=fake).conversation(
        "s-1", __import__("datetime").datetime(2026, 11, 14), __import__("datetime").datetime(2026, 11, 15))
    assert len(fake.queries) == 3 and "'/aigp/'" in fake.queries[2] and "'/aigp/'" not in fake.queries[1]
    assert [hop.source for hop in view.hops] == ["interceptor", "tool"]


def test_every_log_group_aigp_names_lives_under_the_aigp_prefix():
    """Owner 15 Nov: AIGP-named log groups use /aigp/; AWS-fixed paths are exempt. A listed legacy name is a rename
    candidate (docs/ROADMAP.md DR41), never a new one."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[4]
    aws_fixed = ("/aws/lambda/", "/aws/vendedlogs/")
    found = []
    for path in sorted((root / "apps/console/infra/templates").glob("*.yaml")):
        for name in re.findall(r"LogGroupName:\s*(?:!Sub\s*)?\"?(/[^\"\s]+)", path.read_text(encoding="utf-8")):
            if not name.startswith((conversations.AIGP_LOG_PREFIX, *aws_fixed)):
                found.append(f"{path.name}: {name}")
    assert found == []


def test_the_view_joins_model_invocations_by_the_session_in_request_metadata():
    """T-obs-3: invocation lines carry no trace; they join by requestMetadata.aigp_session. Vended and use-case tool
    logs get their own sources."""
    class Logs(FakeLogs):
        def get_query_results(self, queryId):  # noqa: N803
            if queryId == "q1":
                return {"status": "Complete", "results": [row(traceId=TRACE)]}
            lines = (("/aigp/platform/bedrock/model-invocations", {"requestMetadata": {"aigp_session": "s-1"}}),
                     ("/aws/vendedlogs/bedrock-agentcore/gateway/x", {"trace_id": TRACE}),
                     ("/aigp/use-case/probe/search-docs", {"trace_id": TRACE}))
            return {"status": "Complete", "results": [
                row(**{"@timestamp": f"2026-11-14 10:00:0{index}.000", "@log": f"1:{group}", "@message": json.dumps(body)})
                for index, (group, body) in enumerate(lines)]}

    fake = Logs()
    view = conversations.LogsInsightsConversations(prefixes=PREFIXES, client=fake).conversation(
        "s-1", __import__("datetime").datetime(2026, 11, 14), __import__("datetime").datetime(2026, 11, 15))
    assert "`requestMetadata.aigp_session` = 's-1'" in fake.queries[1]
    assert [hop.source for hop in view.hops] == ["invocation", "vended", "tool"] and view.hops[0].trace_id is None


def test_the_conversation_query_grant_is_one_arn_pattern_per_configured_prefix():
    """T-obs-3: the grant derives from the ConversationLogPrefixes parameter (np.toml owns the list), never a copy."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra/tools"))
    import host

    def statements(item):
        if isinstance(item, dict):
            branch = (item.get("Fn::If") or [None, None])[1]
            if isinstance(branch, dict) and branch.get("Sid") == "ConversationQuery":
                yield item
            for value in item.values():
                yield from statements(value)
        elif isinstance(item, list):
            for value in item:
                yield from statements(value)

    (grant,) = statements(host.load_planned_template())
    assert grant["Fn::If"][0] == "HasConversationLogPrefixes"  # empty: no statement, never every log group
    resources = grant["Fn::If"][1]["Resource"]
    assert len(resources) == conversations.MAX_PREFIXES
    assert all(str(item).count("'Ref': 'ConversationLogPrefixes'") == conversations.MAX_PREFIXES for item in resources)


def test_the_view_joins_the_lambda_tool_and_try_agent_lines_by_session_id():
    """T-obs-6: search_docs logs the _aigp trace as the full traceparent, so its line joins by session.id; so does the
    Console's try-agent answer, which logs JSON (LogFormat JSON keeps its extra fields)."""
    class Logs(FakeLogs):
        def get_query_results(self, queryId):  # noqa: N803
            if queryId == "q1":
                return {"status": "Complete", "results": [row(traceId=TRACE)]}
            body = {"event": "aigp.tool.search_docs", "aigp_keys": ["session", "trace"], "session.id": "s-1",
                    "trace_id": f"00-{TRACE}-b7ad6b7169203331-01"}
            return {"status": "Complete", "results": [row(**{"@timestamp": "2026-11-14 10:00:00.000",
                                                             "@log": "1:/aigp/use-case/probe/search-docs",
                                                             "@message": json.dumps(body)})]}

    fake = Logs()
    view = conversations.LogsInsightsConversations(prefixes=PREFIXES, client=fake).conversation(
        "s-1", __import__("datetime").datetime(2026, 11, 14), __import__("datetime").datetime(2026, 11, 15))
    assert "`session.id` = 's-1'" in fake.queries[1] and view.hops[0].event["aigp_keys"] == ["session", "trace"]
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra/tools"))
    import host

    api = host.load_planned_template()["Resources"]["ConsoleApiFunction"]["Properties"]
    assert api["LoggingConfig"]["LogFormat"] == "JSON"


# Platform-wide logs and traces across use cases: GET /v1/observe/platform/logs (the DR16 two-step pattern).
SECRET = "my card is 4111 and the prompt says hello"


@shaped("logs")
class PlatformLogs(FakeLogs):
    """Fake Logs client for the platform logs view across use cases."""
    def get_query_results(self, queryId):  # noqa: N803
        """Answer the per-request stats step, then the span rows."""
        if "| stats " in self.queries[int(queryId[1:]) - 1]:  # step 1 of each request
            return {"status": "Complete", "results": [row(traceId=TRACE, last="2026-11-14 10:00:01.000"),
                                                      row(traceId="1af7651916cd43dd8448eb211c80319c", last="x")]}
        span = {"traceId": TRACE, "spanId": "b7ad6b7169203331", "name": "AgentCore.Runtime.Invoke",
                "status": {"code": "ERROR"}, "durationNano": 2_500_000, "attributes": {"gen_ai.prompt": SECRET},
                "body": SECRET}
        join = {"event": "aigp.call.response", "trace_id": TRACE, "enduser.id": "user-42", "aigp.client.id": "c-1",
                "outcome": "allowed", "status": 200, "request_id": "r-1", "settled_amount": "0.01", "message": SECRET}
        return {"status": "Complete", "results": [
            row(**{"@timestamp": "2026-11-14 10:00:00.000", "@log": "1:aws/spans", "@message": json.dumps(span)}),
            row(**{"@timestamp": "2026-11-14 10:00:01.000", "@log": "1:/aws/lambda/aigp-np-gw-interceptors-response",
                   "@message": json.dumps(join)})]}


def _platform_client(monkeypatch, reader):
    from aigp_console_api.contracts import ScopeRef

    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    monkeypatch.setenv("AIGP_CONSOLE_SOURCE_REVISION", "commit:test")
    monkeypatch.setattr(conversations, "conversations_from_environment", lambda: reader)
    state = ConsoleState()
    state.scopes["application:probe"] = ScopeRef(scope_type="application", safe_ref="application:probe",
                                                 display_name="Probe", security_domain_ref="domain:test")
    return TestClient(create_app(state))


def test_platform_logs_page_the_window_traces_and_allowlist_the_fields(monkeypatch):
    fake = PlatformLogs()
    reader = conversations.LogsInsightsConversations(prefixes=PREFIXES, client=fake)
    http = _platform_client(monkeypatch, reader)
    answer = http.get("/v1/observe/platform/logs", params={"limit": 1, "use_case": "application:probe"},
                      headers=HEADERS)
    assert answer.status_code == 200, answer.text
    page = answer.json()
    assert "service.name` like /^probe/" in fake.queries[0] and "limit 1000" in fake.queries[0]
    assert f"traceId in ['{TRACE}']" in fake.queries[1] and page["trace_ids"] == [TRACE] and page["next_cursor"] == "1"
    span, join = page["events"]
    assert span["status"] == "ERROR" and span["duration_ms"] == 2.5 and span["span_id"] == "b7ad6b7169203331"
    assert join["source"] == "interceptor" and join["outcome"] == "allowed" and join["status"] == "200"
    assert float(join["cost_usd"]) == 0.01
    # The allowlist: no prompt, payload, message or user and client identity leaves.
    assert SECRET not in answer.text and "user-42" not in answer.text and "c-1" not in answer.text
    second = http.get("/v1/observe/platform/logs", params={"cursor": "1"}, headers=HEADERS).json()
    assert second["trace_ids"] == ["1af7651916cd43dd8448eb211c80319c"] and second["next_cursor"] is None


def test_platform_logs_refuse_unauthorised_scopes_bad_windows_and_fail_closed(monkeypatch):
    from datetime import UTC, datetime, timedelta

    http = _platform_client(monkeypatch, None)
    assert http.get("/v1/observe/platform/logs", headers=HEADERS).status_code == 503  # unconfigured: no guess
    assert http.get("/v1/observe/platform/logs", headers={**HEADERS, "X-AIGP-Actions": "build:read"}).status_code == 403
    assert http.get("/v1/observe/platform/logs", params={"use_case": "application:other"},
                    headers=HEADERS).status_code == 403
    now = datetime(2026, 1, 1, tzinfo=UTC)  # any past end: the window checks refuse before the end check matters
    too_long = {"start": (now - timedelta(hours=25)).isoformat(), "end": now.isoformat()}
    assert http.get("/v1/observe/platform/logs", params=too_long, headers=HEADERS).status_code == 422
    backwards = {"start": now.isoformat(), "end": (now - timedelta(hours=1)).isoformat()}
    assert http.get("/v1/observe/platform/logs", params=backwards, headers=HEADERS).status_code == 422
    assert http.get("/v1/observe/platform/logs", params={"limit": 51}, headers=HEADERS).status_code == 422
    assert http.get("/v1/observe/platform/logs", params={"cursor": "x'"}, headers=HEADERS).status_code == 422


def test_platform_logs_pass_the_aws_error_through_unmasked(monkeypatch):
    from botocore.exceptions import ClientError

    class Denied(FakeLogs):
        def start_query(self, **request):
            raise ClientError({"Error": {"Code": "AccessDeniedException",
                                         "Message": "not authorized to perform StartQuery on aws/spans"}}, "StartQuery")

    reader = conversations.LogsInsightsConversations(prefixes=PREFIXES, client=Denied())
    answer = _platform_client(monkeypatch, reader).get("/v1/observe/platform/logs", headers=HEADERS)
    assert answer.status_code == 502
    assert answer.json()["detail"] == "AccessDeniedException: not authorized to perform StartQuery on aws/spans"


def test_a_failed_platform_query_is_unknown_never_partial(monkeypatch):
    class Failed(FakeLogs):
        def get_query_results(self, queryId):  # noqa: N803
            return {"status": "Failed"}

    reader = conversations.LogsInsightsConversations(prefixes=PREFIXES, client=Failed())
    assert _platform_client(monkeypatch, reader).get("/v1/observe/platform/logs", headers=HEADERS).status_code == 504
