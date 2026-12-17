"""Idempotent, revision-safe publication of curated long-term memories."""

from __future__ import annotations

import contextlib
import time
import uuid

from agentic_harness.execution.memory.contracts.models import (
    MemoryAuthorizationRequest,
    MemoryOperation,
    MemoryRecordDraft,
    MemoryResourceType,
    MemoryRevision,
    PublicationStatus,
)
from agentic_harness.execution.memory.contracts.ports import (
    LongTermMemoryStore,
    MemoryAuthorizer,
    MemoryConsistencyBarrier,
    MemoryEvidenceProvider,
    RevisionLedger,
    SpanHook,
    evidence_fields,
    no_evidence,
    noop_event,
    noop_span,
)
from agentic_harness.execution.memory.errors import (
    MemoryProviderError,
    PublicationError,
    RevisionConflictError,
)


def publication_request_identifier(logical_id: str, version: int) -> str:
    """Create an AgentCore-safe stable request identifier."""
    digest = uuid.uuid5(uuid.NAMESPACE_URL, f"{logical_id}:{version}").hex
    return f"publication_{version}_{digest}"


class MemoryPublisher:
    """Coordinate ledger state and idempotent AgentCore batch publication."""

    def __init__(
        self,
        store: LongTermMemoryStore,
        ledger: RevisionLedger,
        *,
        on_event=noop_event,
        span: SpanHook = noop_span,
        authorize: MemoryAuthorizer | None = None,
        evidence_provider: MemoryEvidenceProvider = no_evidence,
        consistency: MemoryConsistencyBarrier | None = None,
        memory_id: str | None = None,
        delete_retry_attempts: int = 6,
        delete_retry_delay_seconds: float = 1.0,
        sleep=time.sleep,
    ) -> None:
        if delete_retry_attempts < 1:
            raise ValueError("delete_retry_attempts must be positive")
        if delete_retry_delay_seconds < 0:
            raise ValueError("delete_retry_delay_seconds cannot be negative")
        self._store = store
        self._ledger = ledger
        self._on_event = on_event
        self._span = span
        self._authorize = authorize
        self._evidence_provider = evidence_provider
        self._consistency = consistency
        self._memory_id = memory_id or getattr(store, "memory_id", None)
        self._delete_retry_attempts = delete_retry_attempts
        self._delete_retry_delay_seconds = delete_retry_delay_seconds
        self._sleep = sleep

    def publish(
        self,
        logical_id: str,
        version: int,
        draft: MemoryRecordDraft,
    ) -> MemoryRevision:
        """Publish once, returning the confirmed revision on safe retries."""
        context = self._evidence()
        self._authorize_effect(
            MemoryAuthorizationRequest(
                operation=MemoryOperation.PUBLISH,
                resource_type=MemoryResourceType.NAMESPACE,
                memory_id=self._memory_id,
                namespace=draft.namespace,
                logical_id=logical_id,
                context=context,
            )
        )
        request_identifier = publication_request_identifier(logical_id, version)
        prepared = draft.model_copy(update={"request_identifier": request_identifier})
        revision = self._ledger.get(logical_id, version)
        if revision is None:
            revision = MemoryRevision(logical_id=logical_id, version=version, draft=prepared)
            try:
                self._ledger.put(revision)
            except RevisionConflictError:
                revision = self._ledger.get(logical_id, version)
                if revision is None:
                    raise
        elif revision.draft != prepared:
            raise RevisionConflictError(
                f"revision {(logical_id, version)} already exists with different content"
            )

        if revision.status == PublicationStatus.CONFIRMED:
            return revision
        if revision.status in {PublicationStatus.SUPERSEDED, PublicationStatus.INVALIDATED}:
            raise PublicationError(f"cannot publish revision in state {revision.status}")

        self._ledger.transition(
            logical_id,
            version,
            expected=frozenset(
                {
                    PublicationStatus.PENDING,
                    PublicationStatus.FAILED,
                    PublicationStatus.PUBLISHING,
                }
            ),
            status=PublicationStatus.PUBLISHING,
        )
        token = str(uuid.uuid5(uuid.NAMESPACE_URL, request_identifier))
        try:
            with self._span("memory.publish", version=version):
                result = self._store.create_records((prepared,), client_token=token)
            if result.failed or not result.successful:
                message = (
                    result.failed[0].error_message
                    if result.failed
                    else "provider returned no successful record"
                )
                raise PublicationError(message or "memory record publication failed")
            record_id = result.successful[0].record_id
            if self._consistency is not None:
                visibility = self._consistency.wait_visible(
                    record_id,
                    namespace=prepared.namespace,
                )
                if not visibility.confirmed:
                    raise PublicationError(
                        "provider acknowledged memory publication before it became visible"
                    )
            confirmed = self._ledger.transition(
                logical_id,
                version,
                expected=frozenset({PublicationStatus.PUBLISHING}),
                status=PublicationStatus.CONFIRMED,
                provider_record_id=record_id,
            )
            self._emit(
                "memory_publication",
                status="confirmed",
                version=version,
                **evidence_fields(context),
            )
            self._emit(
                "memory.write",
                operation="publish",
                status="confirmed",
                version=version,
                **evidence_fields(context),
            )
            self._emit(
                "memory.revision",
                operation="transition",
                status="confirmed",
                version=version,
                **evidence_fields(context),
            )
            return confirmed
        except Exception as error:
            try:
                self._ledger.transition(
                    logical_id,
                    version,
                    expected=frozenset({PublicationStatus.PUBLISHING}),
                    status=PublicationStatus.FAILED,
                    failure_reason=type(error).__name__,
                )
            except RevisionConflictError:
                pass
            self._emit(
                "memory_publication",
                status="failed",
                version=version,
                error_type=type(error).__name__,
                **evidence_fields(context),
            )
            self._emit(
                "memory.write",
                operation="publish",
                status="failed",
                version=version,
                error_type=type(error).__name__,
                **evidence_fields(context),
            )
            if isinstance(error, PublicationError):
                raise
            raise PublicationError("memory publication failed") from error

    def invalidate(self, logical_id: str, version: int) -> MemoryRevision:
        """Remove any provider record before marking a revision invalidated."""
        context = self._evidence()
        current = self._require_revision(logical_id, version)
        self._authorize_effect(
            MemoryAuthorizationRequest(
                operation=MemoryOperation.INVALIDATE,
                resource_type=MemoryResourceType.REVISION,
                memory_id=self._memory_id,
                namespace=current.draft.namespace,
                record_id=current.provider_record_id,
                logical_id=logical_id,
                context=context,
            )
        )
        deleted = self._delete_provider_record(current)
        revision = self._ledger.transition(
            logical_id,
            version,
            expected=frozenset({PublicationStatus.CONFIRMED, PublicationStatus.FAILED}),
            status=PublicationStatus.INVALIDATED,
        )
        self._emit(
            "memory.revision",
            operation="invalidate",
            status="invalidated",
            version=version,
            provider_deleted=deleted,
            **evidence_fields(context),
        )
        return revision

    def supersede(self, logical_id: str, version: int) -> MemoryRevision:
        """Remove the replaced provider record, then mark it superseded."""
        context = self._evidence()
        current = self._require_revision(logical_id, version)
        self._authorize_effect(
            MemoryAuthorizationRequest(
                operation=MemoryOperation.SUPERSEDE,
                resource_type=MemoryResourceType.REVISION,
                memory_id=self._memory_id,
                namespace=current.draft.namespace,
                record_id=current.provider_record_id,
                logical_id=logical_id,
                context=context,
            )
        )
        deleted = self._delete_provider_record(current)
        revision = self._ledger.transition(
            logical_id,
            version,
            expected=frozenset({PublicationStatus.CONFIRMED}),
            status=PublicationStatus.SUPERSEDED,
        )
        self._emit(
            "memory.revision",
            operation="supersede",
            status="superseded",
            version=version,
            provider_deleted=deleted,
            **evidence_fields(context),
        )
        return revision

    def _evidence(self):
        try:
            return self._evidence_provider()
        except Exception:
            return None

    def _require_revision(self, logical_id: str, version: int) -> MemoryRevision:
        revision = self._ledger.get(logical_id, version)
        if revision is None:
            raise PublicationError(f"memory revision {(logical_id, version)} does not exist")
        return revision

    def _delete_provider_record(self, revision: MemoryRevision) -> bool:
        if not revision.provider_record_id:
            return False
        if self._consistency is not None:
            deletion = self._consistency.delete_and_confirm_absent(
                revision.provider_record_id,
                namespace=revision.draft.namespace,
            )
            if not deletion.confirmed:
                raise PublicationError(
                    "provider acknowledged memory deletion before absence was confirmed"
                )
            return True
        # AgentCore Memory deletion is namespace-scoped. Reuse the exact
        # persisted draft namespace so lifecycle transitions cannot target a
        # same-shaped record outside the revision's isolation boundary.
        #
        # Batch publication can acknowledge before the record is deleteable in
        # every data-plane replica. Since this exact namespace was accepted by
        # publication, bounded Validation/BadRequest responses are transient
        # consistency signals rather than permission to advance the ledger.
        for attempt in range(1, self._delete_retry_attempts + 1):
            try:
                return self._store.delete_record(
                    revision.provider_record_id,
                    namespace=revision.draft.namespace,
                )
            except MemoryProviderError as error:
                retryable = error.retryable or error.code in {
                    "BadRequestException",
                    "InternalServerException",
                    "ServiceException",
                    "ServiceUnavailableException",
                    "ThrottledException",
                    "ThrottlingException",
                    "TooManyRequestsException",
                    "ValidationException",
                }
                if not retryable or attempt == self._delete_retry_attempts:
                    raise
                self._sleep(self._delete_retry_delay_seconds)
        raise AssertionError("unreachable provider deletion retry state")

    def _authorize_effect(self, request: MemoryAuthorizationRequest) -> None:
        if self._authorize is not None:
            self._authorize(request)

    def _emit(self, event: str, **fields) -> None:
        with contextlib.suppress(Exception):
            self._on_event(event, **fields)
