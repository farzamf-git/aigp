"""Fail-closed orchestration for governed context sources."""

from __future__ import annotations

from collections.abc import Mapping
from time import monotonic

from agentic_harness.shared.context.sources.contracts import (
    ContextConnectionProfile,
    ContextSourceBatch,
    ContextSourceDefinition,
    ContextSourceEvidence,
    ContextSourceQuery,
    TrustedContextScope,
)
from agentic_harness.shared.context.sources.ports import (
    ContextSourceAccessAuthorizer,
    ContextSourceBudget,
    ContextSourceCache,
    ContextSourceEvidenceHook,
    ContextSourceScanner,
    QueryableContextSource,
)


class ContextSourceError(RuntimeError):
    """Base error carrying a stable, content-free reason code."""

    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


class ContextSourceConfigurationError(ContextSourceError):
    """Source registration or provider wiring is incomplete."""


class ContextSourceAuthorizationError(ContextSourceError):
    """A protected source query was denied."""


class ContextSourceValidationError(ContextSourceError):
    """A provider returned data that cannot cross the source boundary."""


class ContextSourceService:
    """Authorize, budget, cache, invoke, validate, and evidence one source query."""

    def __init__(
        self,
        *,
        definitions: Mapping[str, ContextSourceDefinition],
        providers: Mapping[str, QueryableContextSource],
        authorizer: ContextSourceAccessAuthorizer,
        cache: ContextSourceCache | None = None,
        budget: ContextSourceBudget | None = None,
        scanner: ContextSourceScanner | None = None,
        evidence_hook: ContextSourceEvidenceHook | None = None,
        clock=monotonic,
    ) -> None:
        self._definitions = dict(definitions)
        self._providers = dict(providers)
        self._authorizer = authorizer
        self._cache = cache
        self._budget = budget
        self._scanner = scanner
        self._evidence_hook = evidence_hook
        self._clock = clock
        unknown = set(self._providers) - set(self._definitions)
        if unknown:
            raise ContextSourceConfigurationError(
                "provider_without_definition:" + ",".join(sorted(unknown))
            )

    def query(
        self,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
    ) -> ContextSourceBatch:
        """Execute one query with authorization before every cache/provider access."""

        started = self._clock()
        definition = self._definitions.get(request.source_id)
        if definition is None:
            raise ContextSourceConfigurationError("source_unknown")
        try:
            self._validate_request(definition, request, scope)
            decision = self._authorizer.authorize(definition, request, scope)
            if not decision.allowed:
                raise ContextSourceAuthorizationError(decision.reason_code)

            cached = None
            if self._cache is not None and not definition.no_store:
                cached = self._cache.get(definition, request, scope)
            if cached is not None:
                batch = cached.model_copy(
                    update={
                        "query_id": request.query_id,
                        "policy_decision_ref": decision.decision_ref,
                        "authority_ref": scope.authority_ref,
                        "authority_version": scope.authority_version,
                        "cache_hit": True,
                    }
                )
                self._validate_batch(definition, request, scope, batch)
                self._record(
                    definition,
                    request,
                    scope,
                    batch,
                    started=started,
                    outcome="allowed",
                )
                return batch

            provider = self._providers.get(definition.source_id)
            if provider is None:
                raise ContextSourceConfigurationError("provider_unconfigured")
            reservation = (
                self._budget.reserve(definition, request, scope)
                if self._budget is not None
                else None
            )
            try:
                batch = provider.query(
                    definition,
                    request,
                    scope,
                    policy_decision_ref=decision.decision_ref,
                )
            except BaseException as error:
                if self._budget is not None:
                    self._budget.fail(
                        reservation,
                        definition,
                        request,
                        scope,
                        error,
                    )
                raise
            if self._budget is not None:
                self._budget.complete(
                    reservation,
                    definition,
                    request,
                    scope,
                    batch,
                )
            self._validate_batch(definition, request, scope, batch)
            if self._cache is not None and not definition.no_store:
                self._cache.put(definition, request, scope, batch)
            self._record(
                definition,
                request,
                scope,
                batch,
                started=started,
                outcome="allowed",
            )
            return batch
        except ContextSourceError as exc:
            if definition is not None:
                self._record_failure(definition, request, scope, started, exc.reason_code)
            raise
        except Exception:
            if definition is not None:
                self._record_failure(
                    definition,
                    request,
                    scope,
                    started,
                    "provider_or_integration_failure",
                )
            raise

    @staticmethod
    def _validate_request(
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
    ) -> None:
        if not definition.enabled:
            raise ContextSourceConfigurationError("source_disabled")
        if request.purpose not in definition.allowed_purposes:
            raise ContextSourceAuthorizationError("purpose_not_allowed")
        if request.destination not in definition.allowed_destinations:
            raise ContextSourceAuthorizationError("destination_not_allowed")
        if request.operation not in definition.allowed_operations:
            raise ContextSourceAuthorizationError("operation_not_allowed")
        if len(request.query) > definition.max_query_characters:
            raise ContextSourceValidationError("query_too_large")
        if request.max_results > definition.max_results:
            raise ContextSourceValidationError("result_limit_exceeded")
        if (
            definition.profile is ContextConnectionProfile.USER_DELEGATED
            and scope.principal_ref is None
        ):
            raise ContextSourceAuthorizationError("principal_context_missing")

    def _validate_batch(
        self,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
        batch: ContextSourceBatch,
    ) -> None:
        if batch.query_id != request.query_id:
            raise ContextSourceValidationError("query_id_mismatch")
        if batch.source_id != definition.source_id:
            raise ContextSourceValidationError("source_id_mismatch")
        if batch.source_version != definition.version:
            raise ContextSourceValidationError("source_version_mismatch")
        if batch.provider is not definition.provider:
            raise ContextSourceValidationError("provider_mismatch")
        if batch.authority_ref != scope.authority_ref:
            raise ContextSourceAuthorizationError("authority_ref_mismatch")
        if batch.authority_version != scope.authority_version:
            raise ContextSourceAuthorizationError("authority_version_mismatch")
        if len(batch.items) > min(request.max_results, definition.max_results):
            raise ContextSourceValidationError("provider_result_limit_exceeded")
        for item in batch.items:
            if not item.sensitivity.issubset(definition.allowed_sensitivity):
                raise ContextSourceAuthorizationError("sensitivity_not_allowed")
            if definition.require_citations and (
                item.citation is None or not item.citation.verified
            ):
                raise ContextSourceValidationError("verified_citation_required")
            if self._scanner is not None and self._scanner.violations(definition, item):
                raise ContextSourceValidationError("unsafe_provider_content")

    def _record(
        self,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
        batch: ContextSourceBatch,
        *,
        started: float,
        outcome: str,
        reason_code: str | None = None,
    ) -> None:
        if self._evidence_hook is None:
            return
        self._evidence_hook.record(
            ContextSourceEvidence(
                query_id=request.query_id,
                source_id=definition.source_id,
                source_version=definition.version,
                provider=definition.provider,
                profile=definition.profile,
                purpose=request.purpose,
                destination=request.destination,
                operation=request.operation,
                outcome=outcome,
                result_count=len(batch.items),
                cache_hit=batch.cache_hit,
                latency_ms=max(0.0, (self._clock() - started) * 1000),
                reason_code=reason_code,
                references=scope.evidence_references,
            )
        )

    def _record_failure(
        self,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
        started: float,
        reason_code: str,
    ) -> None:
        if self._evidence_hook is None:
            return
        self._record(
            definition,
            request,
            scope,
            ContextSourceBatch(
                query_id=request.query_id,
                source_id=definition.source_id,
                source_version=definition.version,
                provider=definition.provider,
                policy_decision_ref="failure",
                authority_ref=scope.authority_ref,
                authority_version=scope.authority_version,
                abstention={
                    "code": "source_unavailable",
                    "reason": "source query was not released",
                },
            ),
            started=started,
            outcome="denied",
            reason_code=reason_code,
        )


__all__ = [
    "ContextSourceAuthorizationError",
    "ContextSourceConfigurationError",
    "ContextSourceError",
    "ContextSourceService",
    "ContextSourceValidationError",
]
