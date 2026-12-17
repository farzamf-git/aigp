"""Parameterized, optional Temporal worker harness."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from agentic_harness.execution.durable.backends.temporal.connection import (
    connect_kwargs,
    tracing_interceptors,
)
from agentic_harness.shared.config import AwsEnvironment, as_region

logger = logging.getLogger(__name__)


def start_health_server(port: int = 8080, *, readiness=None, on_probe=None):
    import http.server
    import threading

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - stdlib API
            if self.path not in {
                "/health",
                "/health/live",
                "/health/ready",
            }:
                self.send_response(404)
                self.end_headers()
                return
            ready = True if readiness is None else bool(readiness())
            status = 200 if self.path != "/health/ready" or ready else 503
            self.send_response(status)
            self.end_headers()
            self.wfile.write(b"ready" if ready else b"not ready")
            if on_probe is not None:
                try:
                    on_probe(ready)
                except Exception:  # noqa: BLE001
                    pass

        def log_message(self, *_args):
            pass

    try:
        server = http.server.HTTPServer(("0.0.0.0", port), _Handler)
    except OSError as exc:
        logger.warning("health server not started on :%s: %s", port, exc)
        return None
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


async def run_worker(
    *,
    address: str,
    task_queue: str,
    workflows: Sequence[Any],
    activities: Sequence[Any],
    region: str | AwsEnvironment,
    namespace: str = "default",
    max_concurrent_activities: int | None = None,
    observability_enabled: bool = True,
    workflow_runner: Any | None = None,
    connect_options: dict | None = None,
    health_port: int | None = 8080,
    readiness=None,
    on_health_probe=None,
) -> None:
    from temporalio.client import Client
    from temporalio.worker import Worker

    if health_port is not None:
        start_health_server(
            health_port,
            readiness=readiness,
            on_probe=on_health_probe,
        )
    client = await Client.connect(
        address,
        interceptors=tracing_interceptors(enabled=observability_enabled),
        **connect_kwargs(
            as_region(region),
            namespace=namespace,
            **(connect_options or {}),
        ),
    )
    worker_kwargs: dict[str, Any] = {
        "task_queue": task_queue,
        "workflows": list(workflows),
        "activities": list(activities),
    }
    if max_concurrent_activities is not None:
        worker_kwargs["max_concurrent_activities"] = max_concurrent_activities
    if workflow_runner is not None:
        worker_kwargs["workflow_runner"] = workflow_runner
    worker = Worker(client, **worker_kwargs)
    _install_signal_handlers(worker)
    await worker.run()


def _install_signal_handlers(worker) -> None:
    import asyncio
    import contextlib
    import signal

    with contextlib.suppress(Exception):
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, lambda: worker.shutdown())


__all__ = ["run_worker", "start_health_server"]
