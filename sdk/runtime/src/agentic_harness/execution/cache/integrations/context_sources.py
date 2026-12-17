"""Cache capability adapter for governed context-source results."""

from __future__ import annotations

import json
from datetime import timedelta

from agentic_harness.execution.cache.contracts.models import (
    CacheClass,
    CacheEntry,
    CacheEvent,
    CacheEvidence,
    CacheOutcome,
    CacheScope,
    CacheStatus,
    utc_now,
)
from agentic_harness.execution.cache.integrations.context import CacheIntegration
from agentic_harness.execution.cache.keying.factory import CacheKeyFactory
from agentic_harness.execution.cache.protocols import CacheBackend
from agentic_harness.shared.context.sources import (
    ContextSourceBatch,
    ContextSourceDefinition,
    ContextSourceQuery,
    TrustedContextScope,
)


class HarnessContextSourceCache:
    """Persist source results under identity and authority-bound opaque keys."""

    def __init__(
        self,
        backend: CacheBackend,
        *,
        key_factory: CacheKeyFactory,
        integration: CacheIntegration,
        namespace: str = "context-sources",
        clock=utc_now,
    ) -> None:
        self._backend = backend
        self._factory = key_factory
        self._integration = integration
        self._namespace = namespace
        self._clock = clock

    def get(
        self,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
    ) -> ContextSourceBatch | None:
        key = self._key(definition, request, scope)
        evidence = self._evidence(definition, scope)
        self._integration.authorize("cache:read", key, evidence)
        entry = self._backend.get(key)
        if entry is None:
            self._event("context.cache.read", CacheStatus.MISS, key, evidence, "not_found")
            return None
        try:
            batch = ContextSourceBatch.model_validate(
                json.loads(entry.payload.decode("utf-8"))
            )
        except Exception:
            self._backend.delete(key)
            self._event(
                "context.cache.read",
                CacheStatus.REJECTED,
                key,
                evidence,
                "contract_invalid",
            )
            return None
        self._event("context.cache.read", CacheStatus.HIT, key, evidence, "authorized")
        return batch

    def put(
        self,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
        batch: ContextSourceBatch,
    ) -> None:
        if definition.cache_ttl_seconds < 1:
            return
        key = self._key(definition, request, scope)
        evidence = self._evidence(definition, scope)
        self._integration.authorize("cache:write", key, evidence)
        created_at = self._clock()
        self._backend.put(
            CacheEntry(
                key=key,
                payload=json.dumps(
                    batch.explicit_cache_payload(),
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode("utf-8"),
                created_at=created_at,
                expires_at=created_at + timedelta(seconds=definition.cache_ttl_seconds),
                metadata={
                    "source_id": definition.source_id,
                    "source_version": definition.version,
                },
            )
        )
        self._event("context.cache.write", CacheStatus.WRITE, key, evidence, "authorized")

    def _key(
        self,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
    ):
        cache_scope = CacheScope.private(
            self._namespace,
            tenant_digest=self._factory.digest_reference(
                "tenant", scope.tenant_ref.model_dump(mode="json")
            ),
            subject_digest=(
                self._factory.digest_reference(
                    "principal", scope.principal_ref.model_dump(mode="json")
                )
                if scope.principal_ref is not None
                else None
            ),
            agent_digest=self._factory.digest_reference(
                "agent", scope.agent_ref.model_dump(mode="json")
            ),
            workload_digest=self._factory.digest_reference(
                "workload", scope.workload_ref.model_dump(mode="json")
            ),
            job_digest=self._factory.digest_reference(
                "job", scope.job_ref.model_dump(mode="json")
            ),
            authority_digest=self._factory.digest_reference(
                "authority",
                {
                    "reference": scope.authority_ref.model_dump(mode="json"),
                    "version": scope.authority_version,
                },
            ),
            target_digest=self._factory.digest_reference(
                "source", {"id": definition.source_id, "version": definition.version}
            ),
            policy_digest=self._factory.digest_reference(
                "purpose",
                {
                    "purpose": request.purpose,
                    "destination": request.destination,
                    "operation": request.operation,
                },
            ),
        )
        return self._factory.build(
            cache_class=CacheClass.RETRIEVAL,
            scope=cache_scope,
            material={
                "query": request.query,
                "max_results": request.max_results,
                "page_token": request.page_token,
            },
        )

    @staticmethod
    def _evidence(
        definition: ContextSourceDefinition,
        scope: TrustedContextScope,
    ) -> CacheEvidence:
        return CacheEvidence(
            tenant_ref=scope.tenant_ref.value,
            principal_ref=scope.principal_ref.value if scope.principal_ref else None,
            agent_ref=scope.agent_ref.value,
            workload_ref=scope.workload_ref.value,
            authority_ref=scope.authority_ref.value,
            authority_version=scope.authority_version,
            target_ref=definition.source_id,
        )

    def _event(self, operation, status, key, evidence, reason) -> None:
        self._integration.event_hook(
            CacheEvent(
                operation=operation,
                outcome=CacheOutcome(
                    status=status,
                    cache_class=CacheClass.RETRIEVAL,
                    backend=self._backend.name,
                    reason=reason,
                    key_digest=key.diagnostic_digest,
                ),
                evidence=evidence,
            )
        )


__all__ = ["HarnessContextSourceCache"]
