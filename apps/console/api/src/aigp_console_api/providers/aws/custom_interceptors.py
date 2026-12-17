"""Custom interceptor chain: AIGP's own Gateway interceptors call registered Lambdas.

The native Gateway allows one REQUEST and one RESPONSE interceptor; both stay
AIGP's. Control publishes each client's resolved chain (hub entries, then
spoke entries) in the version head, from the CTL-3 validated bundle refs. This
module runs it, fail closed (race fixes T4, I1 to I5):

- Only numeric version ARNs; ``Version`` and ``CodeSha256`` are read back once
  per process (cold start) before the first call to that version (I3).
- Each call gets a minimal versioned envelope with the native request ID as
  the idempotency key, never a header or token (I2). Every custom Lambda is
  treated as at-least-once: the Gateway retries (I4).
- Transforms run one at a time, hub then spoke, may change only their
  allowlisted JSON pointers under ``/params/arguments/``, and the host
  re-validates the body after each one (I1). Read-only checks then run in
  parallel on the final body.
- ``LOG_ONLY`` entries are invoked and logged but never deny or transform
  (shadow first, I5). An ``ACTIVE`` entry that denies, errors, times out or
  answers off-contract denies the call.
"""

from __future__ import annotations

import copy
import json
import logging
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from enum import StrEnum
from typing import Any, Literal, Protocol

from pydantic import Field, model_validator

from agentic_harness.core.control_bundle import InterceptorRef
from agentic_harness.core.control_catalog import CatalogLevel
from agentic_harness.shared.contracts import ImmutableSchema

CHAIN_SCHEMA = "aigp.custom-interceptor.v1"
MAX_PAYLOAD_BYTES = 6 * 1024 * 1024  # the Gateway payload limit
CHAIN_MARGIN_MS = 2_000  # left for AIGP's own work after the chain, under the 30 s / 60 s timeouts
LOGGER = logging.getLogger(__name__)


class ChainPhase(StrEnum):
    REQUEST = "request"
    RESPONSE = "response"


class ChainKind(StrEnum):
    READ_ONLY = "read_only"  # attested by Control, not trusted by AIGP (I4)
    TRANSFORM = "transform"


class ChainMode(StrEnum):
    LOG_ONLY = "LOG_ONLY"
    ACTIVE = "ACTIVE"


class ChainEntry(InterceptorRef):
    """One registered custom Lambda as Control resolved it for a client."""

    level: CatalogLevel
    phase: ChainPhase
    kind: ChainKind = ChainKind.READ_ONLY
    mode: ChainMode = ChainMode.LOG_ONLY  # shadow first
    timeout_ms: int = Field(default=1_000, ge=50, le=10_000)
    transform_pointers: tuple[str, ...] = Field(default=(), max_length=16)

    @model_validator(mode="after")
    def _check(self) -> ChainEntry:
        if self.kind is ChainKind.TRANSFORM:
            if self.phase is not ChainPhase.REQUEST or not self.transform_pointers:
                raise ValueError("a transform runs on the request and names the pointers it may change")
        elif self.transform_pointers:
            raise ValueError("a read-only entry cannot name transform pointers")
        for pointer in self.transform_pointers:
            parts = pointer.split("/")
            if parts[:3] != ["", "params", "arguments"] or len(parts) < 4 or len(parts) > 8 \
                    or any(not part or not part.replace("_", "").replace("-", "").isalnum() for part in parts[3:]):
                raise ValueError("a transform may change only plain /params/arguments/... pointers")
        return self


class ChainDecision(ImmutableSchema):
    """The closed answer a custom Lambda returns."""

    decision: Literal["allow", "deny"]
    reason: str | None = Field(default=None, pattern=r"^[a-z0-9_]{1,64}$")
    body: dict[str, Any] | None = None


class ChainDenied(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class LambdaInvokerPort(Protocol):
    def configuration(self, function_arn: str) -> Mapping[str, Any]:
        """``GetFunctionConfiguration`` of the exact version ARN."""

    def invoke(self, function_arn: str, payload: bytes) -> bytes:
        """Synchronous invoke of the exact version ARN; raise on a function error."""


class AwsLambdaInvoker:
    """Lambda adapter; the boto3 client carries bounded timeouts and no retries."""

    def __init__(self, client):
        self.client = client

    def configuration(self, function_arn):
        return self.client.get_function_configuration(FunctionName=function_arn)

    def invoke(self, function_arn, payload):
        result = self.client.invoke(FunctionName=function_arn, InvocationType="RequestResponse", Payload=payload)
        if result.get("FunctionError"):
            raise RuntimeError("custom interceptor raised a function error")
        return result["Payload"].read()


def _without(body, pointers):
    body = copy.deepcopy(body)
    for pointer in pointers:
        *path, leaf = pointer.split("/")[1:]
        node = body
        for part in path:
            node = node.get(part) if isinstance(node, dict) else None
        if isinstance(node, dict):
            node.pop(leaf, None)
    return body


def _log(entry, request_id, outcome):
    """The decision log (evidence for both modes); content-free by design."""
    LOGGER.info("Custom interceptor decision", extra={
        "request_id": request_id, "function_arn": entry.function_arn, "level": entry.level.value,
        "phase": entry.phase.value, "mode": entry.mode.value, "outcome": outcome})


class CustomInterceptorChain:
    def __init__(self, invoker: LambdaInvokerPort, *, workers: int = 8, clock: Callable[[], float] = time.monotonic):
        self.invoker, self.clock = invoker, clock
        # Never used as a context manager: a timed-out call must not hold the request.
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="aigp-chain")
        self.verified: set[tuple[str, str]] = set()

    def _verify(self, entry):
        key = (entry.function_arn, entry.code_sha256)
        if key in self.verified:
            return
        found = self.invoker.configuration(entry.function_arn)
        if found.get("Version") != entry.function_arn.rsplit(":", 1)[1] \
                or found.get("CodeSha256") != entry.code_sha256:
            raise ChainDenied("custom_interceptor_code_mismatch")
        self.verified.add(key)

    def _call(self, entry, payload):
        self._verify(entry)
        decision = ChainDecision.model_validate_json(self.invoker.invoke(entry.function_arn, payload))
        if decision.body is not None and (entry.kind is not ChainKind.TRANSFORM or decision.decision != "allow"):
            raise ValueError("only an allowing transform may return a body")
        return decision

    def _submit(self, entry, envelope, body):
        payload = json.dumps({**envelope, "schema_version": CHAIN_SCHEMA, "phase": entry.phase.value,
                              "body": body}, allow_nan=False, separators=(",", ":")).encode()
        if len(payload) > MAX_PAYLOAD_BYTES:
            raise ChainDenied("custom_interceptor_payload_too_large")
        return self.pool.submit(self._call, entry, payload), self.clock()

    def _outcome(self, entry, submitted, deadline, request_id):
        """Return the ACTIVE decision, ``None`` in shadow; raise ``ChainDenied`` for an ACTIVE deny."""
        try:
            future, started = submitted
            decision = future.result(timeout=max(0.0, min(deadline, started + entry.timeout_ms / 1000)
                                                  - self.clock()))
            reason = None if decision.decision == "allow" else decision.reason or "custom_interceptor_denied"
        except ChainDenied as denied:
            decision, reason = None, denied.reason
        except FutureTimeout:
            decision, reason = None, "custom_interceptor_timeout"
        except Exception:
            decision, reason = None, "custom_interceptor_unavailable"
        _log(entry, request_id, reason or "allow")
        if entry.mode is ChainMode.LOG_ONLY:
            return None
        if reason is not None:
            raise ChainDenied(reason)
        return decision

    def run(self, phase, entries, envelope, body, *, revalidate=None, budget_ms=None):
        """Run one phase of the chain and return the (possibly transformed, re-validated) body."""
        entries = sorted((entry for entry in entries if entry.phase is ChainPhase(phase)),
                         key=lambda entry: entry.level is not CatalogLevel.HUB)  # stable: hub, then spoke
        start = self.clock()
        deadline = start + (budget_ms / 1000 if budget_ms is not None else 3600)
        if budget_ms is not None and budget_ms <= 0:
            raise ChainDenied("custom_interceptor_timeout")
        request_id = envelope["request_id"]
        for entry in (item for item in entries if item.kind is ChainKind.TRANSFORM):
            decision = self._outcome(entry, self._submit(entry, envelope, body), deadline, request_id)
            if decision is None or decision.body is None:
                continue
            reason = "custom_interceptor_transform_not_allowed"
            if _without(decision.body, entry.transform_pointers) == _without(body, entry.transform_pointers):
                try:
                    body, reason = (revalidate(decision.body) if revalidate else decision.body), None
                except Exception:
                    reason = "custom_interceptor_transform_invalid"
            if reason is not None:
                _log(entry, request_id, reason)
                raise ChainDenied(reason)
        checks = [(entry, self._submit(entry, envelope, body))
                  for entry in entries if entry.kind is ChainKind.READ_ONLY]
        denied = []
        for entry, submitted in checks:  # collect every decision so shadow entries are always logged
            try:
                self._outcome(entry, submitted, deadline, request_id)
            except ChainDenied as error:
                denied.append(error)
        if denied:
            raise denied[0]  # the first in hub-then-spoke order
        return body


__all__ = [
    "CHAIN_MARGIN_MS",
    "CHAIN_SCHEMA",
    "AwsLambdaInvoker",
    "ChainDecision",
    "ChainDenied",
    "ChainEntry",
    "ChainKind",
    "ChainMode",
    "ChainPhase",
    "CustomInterceptorChain",
    "LambdaInvokerPort",
]
