"""DR16 conversation view: a two-step CloudWatch Logs Insights query by ``session.id``.

Step 1 finds the session's trace IDs in ``aws/spans``; step 2 reads every event on those traces from the configured
log group prefixes (spans, Runtime logs, interceptor join lines, vended and tool logs) in time order, plus the
model invocation lines whose requestMetadata names the session. The platform view (:meth:`platform`) runs the same two
steps across use cases over a time window, one page of traces, allowlisted fields. Read only:
``logs:StartQuery`` and ``logs:GetQueryResults`` (documented-call-paths.yaml observer.conversation-query).
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal, InvalidOperation

import boto3

from agentic_harness.shared.aws import RetryMode, sdk_config
from aigp_console_api.observability_contracts import (
    ConversationHop,
    ConversationView,
    PlatformLogEvent,
    PlatformLogPage,
)

SPANS_LOG_GROUP = "aws/spans"
SESSION_ID = re.compile(r"^[A-Za-z0-9-]{1,128}$")  # the policy session format (shared_gateway.py)
TRACE_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
PREFIX = re.compile(r"^[A-Za-z0-9_./#-]{1,512}$")
QUERY_PREFIXES = 5  # SOURCE logGroups(namePrefix: [...]) takes at most 5 prefixes per query
MAX_PREFIXES = 10  # step 2 runs one query per QUERY_PREFIXES and merges them in time order
# The owner decision (15 Nov): every log group AIGP names lives under this prefix (/aigp/platform/..., /aigp/use-case/
# <prefix>/...); only AWS-fixed paths (/aws/lambda/, /aws/vendedlogs/, aws/spans) sit elsewhere.
AIGP_LOG_PREFIX = "/aigp/"
MAX_TRACES = 50
JOIN_EVENT = "aigp.call"  # the interceptor's one join line per request
RESPONSE_EVENT = "aigp.call.response"  # its response-side join line (shared_gateway._log_response)
# T-obs-3: Bedrock model invocation logs carry the caller's requestMetadata, flattened by Logs Insights; the agent sets
# aigp_session (target-observability.yaml inference carrier), so model hops join by session, not by trace.
INVOCATION_SESSION = "requestMetadata.aigp_session"
# T-obs-6: the session's own log lines (the Lambda tool's, the try-agent answer) join by session.id too: the Lambda
# tool logs the _aigp trace as the full traceparent, which no trace ID filter matches.
SESSION_FIELD = "session.id"
SOURCES = (("aws/spans", "span"), ("/aws/bedrock-agentcore/runtimes/", "runtime"), ("/aws/lambda/", "interceptor"),
           ("/aigp/platform/bedrock/", "invocation"), ("/aws/vendedlogs/bedrock-agentcore/", "vended"),
           (AIGP_LOG_PREFIX + "use-case/", "tool"))
TERMINAL = {"Complete", "Failed", "Cancelled", "Timeout", "Unknown"}
USE_CASE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
MAX_PLATFORM_TRACES = 1000  # step 1's bound; a page is a slice of this newest-first list


class ConversationQueryError(RuntimeError):
    """A Logs Insights query did not complete; the view is unknown, never partial."""


def _quoted(values) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _source(log_group: str) -> str:
    name = log_group.split(":", 1)[-1]  # @log is "<account>:<log group>"
    return next((kind for prefix, kind in SOURCES if name.startswith(prefix)), "other")


def _cost(event: dict) -> Decimal | None:
    """The join line's amounts: every numeric ``*_usd`` field summed (shortcut: the names are the interceptor's, read
    by suffix until its join-line contract is pinned; upgrade to the named fields then)."""
    if event.get("event") == RESPONSE_EVENT:  # #490: the settled amount of the request
        try:
            amount = event.get("settled_amount")
            return Decimal(amount) if isinstance(amount, str) else None
        except InvalidOperation:
            return None
    if event.get("event") != JOIN_EVENT:
        return None
    try:
        amounts = [Decimal(str(value)) for key, value in event.items() if key.endswith("_usd")
                   and isinstance(value, (int, float, str)) and not isinstance(value, bool)]
    except InvalidOperation:
        return None
    return sum(amounts, Decimal(0)) if amounts else None


class LogsInsightsConversations:
    """Conversation and platform log reads over CloudWatch Logs Insights."""
    def __init__(self, *, prefixes: tuple[str, ...], client=None, region_name: str | None = None,
                 poll_seconds: float = 1.0, max_polls: int = 60, sleep: Callable[[float], None] = time.sleep) -> None:
        if not 1 <= len(prefixes) <= MAX_PREFIXES or not all(PREFIX.match(item) for item in prefixes):
            raise ValueError(f"1 to {MAX_PREFIXES} log group prefixes, each {PREFIX.pattern}")
        self._prefixes, self._poll, self._polls, self._sleep = prefixes, poll_seconds, max_polls, sleep
        self._client = client or boto3.Session(region_name=region_name).client(
            "logs", config=sdk_config(connect_timeout=3, read_timeout=10, mode=RetryMode.STANDARD, total_max_attempts=3))

    def _rows(self, query: str, start: datetime, end: datetime) -> list[dict[str, str]]:
        query_id = self._client.start_query(startTime=int(start.timestamp()), endTime=int(end.timestamp()),
                                            queryString=query, limit=10000)["queryId"]
        for _ in range(self._polls):
            result = self._client.get_query_results(queryId=query_id)
            if result["status"] in TERMINAL:
                if result["status"] != "Complete":
                    raise ConversationQueryError(f"Logs Insights query {query_id} ended {result['status']}")
                return [{cell["field"]: cell["value"] for cell in row} for row in result.get("results", ())]
            self._sleep(self._poll)
        raise ConversationQueryError(f"Logs Insights query {query_id} did not complete in {self._polls} polls")

    def _trace_events(self, traces, extra: str, start: datetime, end: datetime) -> list[tuple[dict, dict]]:
        """Step 2 for both views: every event on ``traces`` (plus ``extra`` filter terms) under the prefixes, in time
        order, as (row, parsed message)."""
        rows = sorted((row for index in range(0, len(self._prefixes), QUERY_PREFIXES) for row in self._rows(
            f"SOURCE logGroups(namePrefix: [{_quoted(self._prefixes[index:index + QUERY_PREFIXES])}]) "
            f"| filter traceId in [{_quoted(traces)}] or trace_id in [{_quoted(traces)}]{extra} "
            "| fields @timestamp, @log, @message | sort @timestamp asc", start, end)),
            key=lambda row: row.get("@timestamp", ""))
        parsed = []
        for row in rows:
            try:
                event = json.loads(row.get("@message", ""))
            except ValueError:
                event = {"message": row.get("@message", "")}
            parsed.append((row, event if isinstance(event, dict) else {"message": event}))
        return parsed

    def platform(self, start: datetime, end: datetime, *, use_case: str | None, offset: int,
                 limit: int) -> PlatformLogPage:
        """Platform-wide events across use cases: step 1 lists the window's traces in ``aws/spans`` newest first
        (optionally one use case's), step 2 reads one page of those traces' events. Allowlisted fields only."""
        if use_case is not None and not USE_CASE_ID.match(use_case):
            raise ValueError("use_case must match " + USE_CASE_ID.pattern)
        # shortcut: the use case is matched on the span's service name or aigp.use_case attribute, not yet read back
        # live (the read-only check role may not query aws/spans); upgrade to the register's runtime ARN if they differ.
        where = (f"| filter `resource.attributes.service.name` like /^{re.escape(use_case)}/ "
                 f"or `attributes.aigp.use_case` = '{use_case}' " if use_case else "")
        traces = [row["traceId"] for row in self._rows(
            f"SOURCE logGroups(namePrefix: ['{SPANS_LOG_GROUP}']) {where}"
            f"| stats max(@timestamp) as last by traceId | sort last desc | limit {MAX_PLATFORM_TRACES}", start, end)
            if TRACE_ID.match(row.get("traceId", ""))]
        page = traces[offset:offset + limit]
        events = self._trace_events(page, "", start, end) if page else []
        return PlatformLogPage(
            start=start, end=end, use_case=use_case, trace_ids=tuple(page),
            events=tuple(_platform_event(row, event) for row, event in events),
            next_cursor=str(offset + limit) if offset + limit < len(traces) else None,
            truncated=len(traces) >= MAX_PLATFORM_TRACES)

    def conversation(self, session_id: str, start: datetime, end: datetime) -> ConversationView:
        """Return one AgentCore session's traces and events in a time window."""
        if not SESSION_ID.match(session_id):
            raise ValueError("session_id must match " + SESSION_ID.pattern)
        traces = sorted({row["traceId"] for row in self._rows(
            f"SOURCE logGroups(namePrefix: ['{SPANS_LOG_GROUP}']) | filter `attributes.session.id` = '{session_id}' "
            "| stats count(*) by traceId", start, end) if TRACE_ID.match(row.get("traceId", ""))})[:MAX_TRACES]
        if not traces:
            return ConversationView(session_id=session_id, trace_ids=(), hops=())
        hops = []
        for row, event in self._trace_events(
                traces, f" or `{INVOCATION_SESSION}` = '{session_id}' or `{SESSION_FIELD}` = '{session_id}'", start, end):
            hops.append(ConversationHop(
                timestamp=row.get("@timestamp", ""), source=_source(row.get("@log", "")),
                log_group=row.get("@log", "").split(":", 1)[-1], trace_id=event.get("traceId") or event.get("trace_id"),
                name=event.get("name") or event.get("event"), cost_usd=_cost(event), event=event))
        costs = [hop.cost_usd for hop in hops if hop.cost_usd is not None]
        return ConversationView(session_id=session_id, trace_ids=tuple(traces), hops=tuple(hops),
                                cost_usd=sum(costs, Decimal(0)) if costs else None)


def _text(value, size: int = 256) -> str | None:
    return value[:size] if isinstance(value, str) and value else None


def _platform_event(row: dict, event: dict) -> PlatformLogEvent:
    """The allowlist: identifiers, names, status codes and timings. Messages, attributes, prompts, payloads, user
    and client identities never leave (observability rules)."""
    status = event.get("status")
    if isinstance(status, dict):  # an OTel span's status {"code": ...}
        status = status.get("code")
    duration = event.get("durationNano")
    return PlatformLogEvent(
        timestamp=row.get("@timestamp", ""), source=_source(row.get("@log", "")),
        log_group=row.get("@log", "").split(":", 1)[-1],
        trace_id=_text(event.get("traceId") or event.get("trace_id"), 64),
        span_id=_text(event.get("spanId"), 64), name=_text(event.get("name") or event.get("event")),
        status=_text(status if isinstance(status, str) else str(status) if isinstance(status, int) else None, 64),
        outcome=_text(event.get("outcome"), 64), request_id=_text(event.get("request_id"), 128),
        duration_ms=duration / 1e6 if isinstance(duration, (int, float)) and not isinstance(duration, bool) else None,
        cost_usd=_cost(event))


def conversations_from_environment() -> LogsInsightsConversations | None:
    """None (the route answers 503) unless the hosted stack sets AIGP_OBSERVER_CONVERSATION_LOG_PREFIXES."""
    prefixes = tuple(item.strip() for item in os.getenv("AIGP_OBSERVER_CONVERSATION_LOG_PREFIXES", "").split(",")
                     if item.strip())
    if not prefixes:
        return None
    from aigp_console_api.observability_plane import ObserverConfig  # lazy, as log_masking.py

    return LogsInsightsConversations(prefixes=prefixes, region_name=ObserverConfig.from_environment().region)


__all__ = ["AIGP_LOG_PREFIX", "ConversationQueryError", "LogsInsightsConversations", "conversations_from_environment"]
