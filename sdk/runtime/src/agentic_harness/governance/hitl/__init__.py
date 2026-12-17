"""Public API for the ownership-based HITL capability."""

from typing import TYPE_CHECKING

from agentic_harness.governance.hitl.certification import (
    HitlCertificationEvidence,
    HitlCertificationScope,
)
from agentic_harness.governance.hitl.contracts import (
    ClaimCommand,
    DecisionCommand,
    DecisionOutcome,
    DecisionResult,
    ReviewDecision,
    ReviewEvent,
    ReviewOutcome,
    ReviewPage,
    ReviewQueueQuery,
    ReviewResumeAcceptance,
    ReviewResumeRequest,
    ReviewSource,
    ReviewState,
    ReviewTask,
    digest_text,
    utc_now,
)
from agentic_harness.governance.hitl.decisions import (
    DecisionCommitPlan,
    TransitionCommitPlan,
    command_fingerprint,
    prepare_decision,
    prepare_event,
    prepare_transition,
    transaction_token,
    validate_replay_fingerprint,
)
from agentic_harness.governance.hitl.integrations import HITL_API_IMAGE
from agentic_harness.governance.hitl.lifecycle import (
    HitlError,
    ReviewAlreadyResolved,
    ReviewConflict,
    ReviewCursorExpired,
    ReviewLeaseDenied,
    ReviewNotFound,
    cancel,
    claim,
    expire,
    release,
    reopen,
    request,
    resolve,
)
from agentic_harness.governance.hitl.ports import (
    ReviewAuthorizationDecision,
    ReviewAuthorizationPort,
    ReviewAuthorizationResource,
    ReviewExpiryIntent,
    ReviewReleaseIntent,
    ReviewRepository,
    ReviewResumePort,
)
from agentic_harness.governance.hitl.queueing import normalize_queue_query, review_queue_sort_key
from agentic_harness.governance.hitl.streaming import (
    StreamReauthorizationPlan,
    heartbeat_frame,
    parse_last_event_id,
    reconnect_frame,
    review_event_frame,
)

if TYPE_CHECKING:
    from agentic_harness.governance.hitl.telemetry import HitlEvidence

__all__ = [
    "ClaimCommand",
    "DecisionCommand",
    "DecisionCommitPlan",
    "DecisionOutcome",
    "DecisionResult",
    "HitlError",
    "HitlEvidence",
    "HITL_API_IMAGE",
    "HitlCertificationEvidence",
    "HitlCertificationScope",
    "ReviewAlreadyResolved",
    "ReviewAuthorizationDecision",
    "ReviewAuthorizationPort",
    "ReviewAuthorizationResource",
    "ReviewConflict",
    "ReviewCursorExpired",
    "ReviewDecision",
    "ReviewEvent",
    "ReviewExpiryIntent",
    "ReviewLeaseDenied",
    "ReviewNotFound",
    "ReviewPage",
    "ReviewQueueQuery",
    "ReviewReleaseIntent",
    "ReviewOutcome",
    "ReviewRepository",
    "ReviewResumeAcceptance",
    "ReviewResumeRequest",
    "ReviewResumePort",
    "ReviewSource",
    "ReviewState",
    "ReviewTask",
    "StreamReauthorizationPlan",
    "TransitionCommitPlan",
    "cancel",
    "claim",
    "command_fingerprint",
    "digest_text",
    "expire",
    "heartbeat_frame",
    "normalize_queue_query",
    "parse_last_event_id",
    "prepare_decision",
    "prepare_event",
    "prepare_transition",
    "reconnect_frame",
    "release",
    "reopen",
    "request",
    "resolve",
    "review_event_frame",
    "review_queue_sort_key",
    "transaction_token",
    "utc_now",
    "validate_replay_fingerprint",
]


def __getattr__(name: str):
    """Load the optional Contracts evidence adapter only when requested."""

    if name == "HitlEvidence":
        from agentic_harness.governance.hitl.telemetry import HitlEvidence

        return HitlEvidence
    raise AttributeError(name)
