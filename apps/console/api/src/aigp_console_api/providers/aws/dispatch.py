"""AWS EventBridge adapter for durable Console work requests."""

from __future__ import annotations

import json
from typing import Any

import boto3

from agentic_harness.shared.aws import RetryMode, sdk_config


class EventBridgeWorkRequestDispatcher:
    """Publish CI/CD commands without running long mutations in Lambda."""

    def __init__(
        self,
        *,
        event_bus_name: str,
        region_name: str | None,
        session: boto3.Session | None = None,
    ) -> None:
        resolved_session = session or boto3.Session(region_name=region_name)
        self._client = resolved_session.client(
            "events",
            config=sdk_config(connect_timeout=3, read_timeout=5, mode=RetryMode.ADAPTIVE, total_max_attempts=3),
        )
        self._event_bus_name = event_bus_name

    def dispatch(self, *, operation: str, detail: dict[str, Any]) -> str:
        response = self._client.put_events(
            Entries=[
                {
                    "EventBusName": self._event_bus_name,
                    "Source": "aigp.console",
                    "DetailType": operation,
                    "Detail": json.dumps(detail, sort_keys=True, separators=(",", ":")),
                }
            ]
        )
        if response.get("FailedEntryCount", 0):
            entry = response.get("Entries", [{}])[0]
            raise RuntimeError(
                f"event dispatch failed: {entry.get('ErrorCode', 'unknown_error')}"
            )
        entry_id = response.get("Entries", [{}])[0].get("EventId")
        if not entry_id:
            raise RuntimeError("event dispatch did not return an event identifier")
        return f"eventbridge:{entry_id}"


__all__ = ["EventBridgeWorkRequestDispatcher"]
