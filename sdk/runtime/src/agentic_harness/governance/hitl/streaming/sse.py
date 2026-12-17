"""Safe Server-Sent Events framing over durable ordered review events."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from agentic_harness.governance.hitl.contracts import ReviewEvent
from agentic_harness.governance.hitl.lifecycle import ReviewCursorExpired

_ERROR_CODE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")


def parse_last_event_id(value: str | None) -> int:
    """Parse an SSE resume cursor without accepting negative positions."""

    if value is None or value == "":
        return 0
    try:
        sequence = int(value)
    except ValueError as exc:
        raise ReviewCursorExpired("Last-Event-ID must be an integer") from exc
    if sequence < 0:
        raise ReviewCursorExpired("Last-Event-ID cannot be negative")
    return sequence


def review_event_frame(event: ReviewEvent) -> str:
    """Encode one bounded review event as a standards-compliant SSE frame."""

    data = json.dumps(event.model_dump(mode="json"), separators=(",", ":"))
    safe_event_type = event.event_type.replace("\r", "").replace("\n", "")
    return f"id: {event.sequence}\nevent: {safe_event_type}\ndata: {data}\n\n"


def heartbeat_frame(comment: str = "keepalive") -> str:
    """Encode a comment heartbeat that does not advance the event cursor."""

    safe_comment = comment.replace("\r", " ").replace("\n", " ").strip() or "keepalive"
    return f": {safe_comment}\n\n"


def reconnect_frame(retry_milliseconds: int) -> str:
    """Ask an SSE client to reconnect and resume with ``Last-Event-ID``."""

    if retry_milliseconds < 1:
        raise ValueError("retry_milliseconds must be positive")
    return f"retry: {retry_milliseconds}\nevent: reconnect\ndata: {{}}\n\n"


def terminal_error_frame(
    error_code: str,
    *,
    retry_milliseconds: int | None = None,
) -> str:
    """Emit one bounded terminal error without advancing the durable cursor."""

    if not _ERROR_CODE.fullmatch(error_code):
        raise ValueError("error_code must be a bounded machine-readable identifier")
    if retry_milliseconds is not None and retry_milliseconds < 1:
        raise ValueError("retry_milliseconds must be positive")
    payload: dict[str, str | int | bool] = {
        "code": error_code,
        "retryable": retry_milliseconds is not None,
    }
    if retry_milliseconds is not None:
        payload["retry_milliseconds"] = retry_milliseconds
    data = json.dumps(payload, separators=(",", ":"))
    retry = f"retry: {retry_milliseconds}\n" if retry_milliseconds is not None else ""
    return f"{retry}event: stream.error\ndata: {data}\n\n"


@dataclass(frozen=True)
class StreamReauthorizationPlan:
    """Bound one authorized SSE connection by application policy."""

    heartbeat_seconds: int
    connection_seconds: int
    reconnect_milliseconds: int = 1000

    def __post_init__(self) -> None:
        if self.heartbeat_seconds < 1:
            raise ValueError("heartbeat_seconds must be positive")
        if self.connection_seconds < self.heartbeat_seconds:
            raise ValueError("connection_seconds must be at least one heartbeat")
        if self.reconnect_milliseconds < 1:
            raise ValueError("reconnect_milliseconds must be positive")

    @property
    def loops_per_connection(self) -> int:
        """Return the maximum heartbeat loops before reconnecting."""

        return max(1, self.connection_seconds // self.heartbeat_seconds)

    @property
    def loops_per_authorization(self) -> int:
        """Compatibility alias; authorization now occurs on every connection."""

        return self.loops_per_connection

    def is_due(self, completed_loops: int) -> bool:
        """Return whether this connection must end before the next read."""

        return completed_loops >= self.loops_per_connection

    @staticmethod
    def authorization_deadline(
        *,
        expires_at: datetime | None,
        authenticated_at: datetime | None,
        max_auth_age_seconds: int,
    ) -> datetime | None:
        """Return the earliest credential deadline governing a live stream."""

        auth_deadline = (
            authenticated_at + timedelta(seconds=max_auth_age_seconds)
            if authenticated_at is not None
            else None
        )
        deadlines = [deadline for deadline in (expires_at, auth_deadline) if deadline is not None]
        return min(deadlines) if deadlines else None
