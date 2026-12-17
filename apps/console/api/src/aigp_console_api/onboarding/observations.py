"""Bounded, read-only collection of already authorized infrastructure evidence."""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import UTC, datetime, timedelta
from time import monotonic

from aigp_console_api.onboarding.observation_contracts import RuntimeInfrastructureEvidence
from aigp_console_api.onboarding_contracts import content_digest

MAX_BINDINGS = 8
MAX_COLLECTION_SECONDS = 18
# A timed-out read cannot be interrupted safely. Keep a process-wide cap rather
# than starting another pool of blocked workers for each incoming request.
_READS = ThreadPoolExecutor(max_workers=MAX_BINDINGS, thread_name_prefix="aigp-runtime-read")


def _unavailable(binding, reason):
    stamp = datetime.now(UTC)
    configuration = getattr(binding, "configuration_digest", None) or "not-recorded"
    digest = content_digest({
        "binding_ref": binding.binding_ref, "application_ref": binding.application_ref,
        "environment": binding.environment, "scope_ref": binding.scope_ref,
        "configuration_digest": configuration, "observed_at": stamp, "reason": reason,
    })
    return RuntimeInfrastructureEvidence(
        binding_ref=binding.binding_ref, application_ref=binding.application_ref,
        environment=binding.environment, scope_ref=binding.scope_ref,
        provider="approved-runtime-read-port", observed_at=stamp,
        expires_at=stamp + timedelta(seconds=30), infrastructure_status="unavailable",
        expected_configuration_digest=configuration, observation_digest=digest,
        source="aigp-runtime-observation-collector", reason_code=reason,
    )


def collect_runtime_observations(provider, bindings, *, application_ref, environment,
                                 scope_ref, deadline_seconds=MAX_COLLECTION_SECONDS):
    """Return exact scoped rows within one deadline, without joining late reads.

    The caller must check current read grants before calling this port. Binding
    membership is repeated here before any provider IO. Pending reads are
    cancelled; already-running reads remain bounded by the shared eight workers
    and the native client's independent short connection/read timeouts.
    """
    values = tuple(bindings)
    if (not isinstance(deadline_seconds, (int, float)) or isinstance(deadline_seconds, bool)
            or not math.isfinite(deadline_seconds) or not 0 < deadline_seconds <= MAX_COLLECTION_SECONDS):
        raise ValueError("Runtime collection requires a bounded positive deadline")
    expected = (application_ref, environment, scope_ref)
    if (len(values) > MAX_BINDINGS
            or len({value.binding_ref for value in values}) != len(values)
            or any((value.application_ref, value.environment, value.scope_ref) != expected
                   for value in values)):
        raise ValueError("Runtime collection requires unique exact authorized bindings")
    if not values:
        return ()
    deadline = monotonic() + deadline_seconds
    submitted = {}
    for value in values:
        try:
            submitted[value.binding_ref] = _READS.submit(
                provider.observe, binding_ref=value.binding_ref,
                application_ref=application_ref, environment=environment, scope_ref=scope_ref,
            )
        except Exception:
            submitted[value.binding_ref] = None
    completed, pending = wait(
        tuple(future for future in submitted.values() if future is not None),
        timeout=max(0, deadline - monotonic()),
    )
    for future in pending:
        future.cancel()
    output = []
    for value in values:
        future = submitted[value.binding_ref]
        if future is None:
            output.append(_unavailable(value, "native-runtime-observation-unavailable"))
        elif future not in completed:
            output.append(_unavailable(value, "native-runtime-observation-timeout"))
        else:
            try:
                result = future.result()
                observation = RuntimeInfrastructureEvidence.model_validate(
                    result.model_dump(mode="json") if hasattr(result, "model_dump") else result)
                if ((observation.binding_ref, observation.application_ref,
                     observation.environment, observation.scope_ref)
                        != (value.binding_ref, *expected)
                        or observation.observed_at > datetime.now(UTC)
                        or getattr(value, "configuration_digest", observation.expected_configuration_digest)
                        != observation.expected_configuration_digest):
                    raise ValueError("Native runtime observation changed its approved binding")
                output.append(observation)
            except Exception:
                output.append(_unavailable(value, "native-runtime-observation-unavailable"))
    return tuple(output)
