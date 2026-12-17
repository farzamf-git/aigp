"""Per use case and stage leases for the hook-up flow (race fixes T6 part 2, T8, C1, C3).

One lease per ``(use case, stage)``. Its owner token is ``kit digest + stage + attempt_seq``, so a
duplicate dispatch of the same attempt is a no-op (C1), a second promotion is refused while the
lease is live, and an older ``release_seq`` is refused. A lease has a ``lease_until``; an expired
lease is taken over only by the reconciler, and only after it read the provider state and found
the previous attempt settled (T8, C3). A lease whose holder ended without releasing it (a failed,
timed-out or aborted execution) is taken over at once when ``holder_settled`` reads the provider
and finds nothing changing; any unknown provider state keeps it refused. Writes are conditional (``put_if_absent`` and
``put_if_version`` on DynamoDB), so two writers never both win.
"""

from __future__ import annotations

from collections.abc import Callable, MutableMapping
from datetime import datetime, timedelta

from pydantic import Field

from agentic_harness.core.clock import Clock
from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.contracts import WorkerDocument
from aigp_console_api.work import put_once


class LeaseRefused(RuntimeError):
    """The lease is held by another attempt, stale, or needs the reconciler first."""


class StageLease(ImmutableSchema):
    use_case_ref: str = Field(min_length=1, max_length=512)
    stage: str = Field(min_length=1, max_length=64)
    kit_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    release_seq: int = Field(ge=1)
    attempt_seq: int = Field(ge=1)
    lease_until: datetime
    version: int = Field(default=1, ge=1)

    @property
    def owner_token(self) -> str:
        return f"{self.kit_digest}:{self.stage}:{self.attempt_seq}"


def lease_ref(use_case_ref: str, stage: str) -> str:
    return f"stage-lease:{use_case_ref}:{stage}"


def _read(documents: MutableMapping, ref: str) -> StageLease | None:
    document = documents.get(ref)
    return None if document is None else StageLease.model_validate(document.attributes)


def _document(lease: StageLease) -> WorkerDocument:
    ref = lease_ref(lease.use_case_ref, lease.stage)
    return WorkerDocument(document_ref=ref, attributes=lease.model_dump(mode="json"), version=lease.version)


def _replace(documents: MutableMapping, current: StageLease, new: StageLease) -> None:
    ref, value = lease_ref(new.use_case_ref, new.stage), _document(new)
    conditional = getattr(documents, "put_if_version", None)
    if conditional is not None:
        if not conditional(ref, value, expected_version=current.version):
            raise LeaseRefused("the lease changed while it was being replaced")
    elif _read(documents, ref) != current:
        raise LeaseRefused("the lease changed while it was being replaced")
    else:
        documents[ref] = value


def acquire(documents: MutableMapping, *, use_case_ref: str, stage: str, kit_digest: str, release_seq: int,
            attempt_seq: int, clock: Clock, ttl: timedelta,
            holder_settled: Callable[[StageLease], bool] | None = None) -> StageLease:
    """Take the lease for one attempt, or return it unchanged when this attempt already holds it.

    ``holder_settled(current)`` is True only when the holder's run is terminal and its stack is not
    changing; then the lease is replaced now (CAS on the version), with no wait for ``lease_until``.
    """
    wanted = StageLease(use_case_ref=use_case_ref, stage=stage, kit_digest=kit_digest, release_seq=release_seq,
                        attempt_seq=attempt_seq, lease_until=clock.now() + ttl)
    ref = lease_ref(use_case_ref, stage)
    if put_once(documents, ref, _document(wanted)):
        return wanted
    current = _read(documents, ref)
    if current is None:
        raise LeaseRefused("the lease vanished during acquisition; retry")
    if current.owner_token == wanted.owner_token and current.release_seq == release_seq:
        return current  # duplicate dispatch of the same attempt (C1)
    if release_seq < current.release_seq:
        raise LeaseRefused(f"release_seq {release_seq} is older than the stage's {current.release_seq}")
    if holder_settled is not None and holder_settled(current):
        taken = wanted.model_copy(update={"version": current.version + 1})
        _replace(documents, current, taken)
        return taken
    if clock.now() < current.lease_until:
        raise LeaseRefused(f"{stage} of {use_case_ref} is held by attempt {current.attempt_seq}")
    raise LeaseRefused("the previous lease expired; the reconciler must read the provider state first")


def reconcile(documents: MutableMapping, *, use_case_ref: str, stage: str, clock: Clock,
              provider_settled: Callable[[StageLease], bool]) -> bool:
    """Free an expired lease only after the provider shows the previous attempt settled."""
    ref = lease_ref(use_case_ref, stage)
    current = _read(documents, ref)
    if current is None:
        return True
    if clock.now() < current.lease_until or not provider_settled(current):
        return False
    # Expire in place (CAS on the version) so a later acquire sees an expired, settled lease.
    _replace(documents, current, current.model_copy(update={"lease_until": clock.now(), "version": current.version + 1}))
    documents.pop(ref, None)
    return True


def release(documents: MutableMapping, lease: StageLease) -> None:
    """Remove the lease only if this attempt still owns it."""
    ref = lease_ref(lease.use_case_ref, lease.stage)
    current = _read(documents, ref)
    if current is not None and current.owner_token == lease.owner_token:
        documents.pop(ref, None)


__all__ = ["LeaseRefused", "StageLease", "acquire", "lease_ref", "reconcile", "release"]
