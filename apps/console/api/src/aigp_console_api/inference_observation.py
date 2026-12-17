"""Content-free Console inference observations; no provider IO."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import UTC, datetime

LOGGER = logging.getLogger("aigp.console.inference")
LOGGER.setLevel(logging.INFO)
EVENTS = {"admitted", "dispatch", "provider-response", "outcome"}
OUTCOMES = {"succeeded", "provider-error", "invalid-proposal", "uncertain", "initialization-failed"}
SAFE_ERROR_CODES = {
    "AccessDeniedException", "ThrottlingException", "ValidationException",
    "ModelTimeoutException", "ServiceUnavailableException", "InternalServerException",
    "ModelErrorException", "ModelNotReadyException",
}

# Converse usage fields as Bedrock names them; an absent field stays absent.
USAGE_FIELDS = ("inputTokens", "outputTokens", "totalTokens", "cacheReadInputTokens", "cacheWriteInputTokens")


class InferenceObservation:
    def __init__(self, request_ref, model_id, region):
        if not re.fullmatch(r"assistant-proposal:[0-9a-f-]{36}", request_ref):
            raise ValueError("Opaque proposal identity required")
        if not isinstance(model_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,256}", model_id):
            raise ValueError("Registered model identity required")
        if not isinstance(region, str) or not re.fullmatch(r"[a-z]{2}-[a-z]+-[0-9]", region):
            raise ValueError("Exact provider region required")
        self.request_ref, self.model_id, self.region = request_ref, model_id, region
        self.dispatch_started = False
        self._terminal_observation = None

    def emit(self, event, *, response=None, outcome=None, error=None):
        if event not in EVENTS or outcome is not None and outcome not in OUTCOMES:
            raise ValueError("Unknown observation category")
        if event == "outcome" and self._terminal_observation is not None:
            return self._terminal_observation
        if event == "dispatch":
            self.dispatch_started = True
        value = {
            "schema_version": "aigp.console.content-free-inference.v1",
            "request_ref": self.request_ref,
            "event": event,
            "observed_at": datetime.now(UTC).isoformat(),
            "endpoint": f"bedrock-runtime.{self.region}.amazonaws.com",
            "api": "Converse",
            "model_ref": self.model_id,
            "region": self.region,
            "content_capture": False,
        }
        if outcome:
            value["outcome"] = outcome
        if isinstance(response, dict):
            meta = response.get("ResponseMetadata", {})
            if isinstance(meta, dict):
                request_id = meta.get("RequestId")
                if isinstance(request_id, str) and 0 < len(request_id) <= 256:
                    value["provider_request_digest"] = "sha256:" + hashlib.sha256(
                        request_id.encode()
                    ).hexdigest()
                status = meta.get("HTTPStatusCode")
                if type(status) is int and 100 <= status <= 599:
                    value["provider_http_status"] = status
            usage = response.get("usage", {})
            if isinstance(usage, dict):
                for name in USAGE_FIELDS:
                    units = usage.get(name)
                    if type(units) is int and 0 <= units <= 10_000_000:
                        value[name] = units
        if error is not None:
            # Only bounded categories enter logs, never str(error), its payload,
            # headers, ARN, prompt, response text or a raw principal identity.
            error_response = getattr(error, "response", {})
            error_data = error_response.get("Error") if isinstance(error_response, dict) else None
            code = error_data.get("Code") if isinstance(error_data, dict) else None
            value["error_category"] = code if isinstance(code, str) and code in SAFE_ERROR_CODES else "unclassified"
        if event == "outcome":
            # A surrounding fallback can close initialization failures, while
            # preserving the more precise outcome already recorded by the
            # provider or proposal validator. Exporter failure never retries it.
            self._terminal_observation = value
        try:
            LOGGER.info(json.dumps(value, separators=(",", ":"), sort_keys=True))
        except Exception:  # Exporter errors must not replay or alter a provider call.
            # Independent delivery measurement will expose the missing event.
            value = {**value, "local_delivery": "unavailable"}
            if event == "outcome":
                self._terminal_observation = value
            return value
        return value
