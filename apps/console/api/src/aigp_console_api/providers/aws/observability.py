"""CloudWatch dashboard writer for the Executor's Create views (plan WP OBS-1)."""

from __future__ import annotations

import json

import boto3

from agentic_harness.shared.aws import RetryMode, sdk_config


class CloudWatchDashboardWriter:
    """Writes Console-planned CloudWatch dashboards."""
    def __init__(self, *, region_name: str | None, session: boto3.Session | None = None) -> None:
        self._client = (session or boto3.Session(region_name=region_name)).client(
            "cloudwatch", config=sdk_config(connect_timeout=3, read_timeout=5, mode=RetryMode.STANDARD, total_max_attempts=3))

    def put(self, name: str, body: dict) -> None:
        """Write a dashboard; raise when CloudWatch returns validation messages."""
        response = self._client.put_dashboard(DashboardName=name, DashboardBody=json.dumps(body, sort_keys=True))
        # PutDashboard reports invalid widgets as validation messages, not as an error.
        if response.get("DashboardValidationMessages"):
            raise RuntimeError(f"CloudWatch refused dashboard {name}: {response['DashboardValidationMessages']}")


def dashboard_writer() -> CloudWatchDashboardWriter:
    """Used when a hosted stack sets ``AIGP_OBSERVER_DASHBOARDS=cloudwatch``."""
    from aigp_console_api.observability_plane import ObserverConfig  # lazy, as log_masking.py

    return CloudWatchDashboardWriter(region_name=ObserverConfig.from_environment().region)


__all__ = ["CloudWatchDashboardWriter", "dashboard_writer"]
