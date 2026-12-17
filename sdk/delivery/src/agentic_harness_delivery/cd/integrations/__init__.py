"""Ports implemented by provider and application composition layers."""

from agentic_harness_delivery.cd.integrations.ports import (
    CandidateDeploymentPort,
    CandidateObserver,
    Clock,
    IdGenerator,
    PromotionAuthorizer,
    PromotionGateEvaluator,
    PromotionRecorder,
    ReleaseVerifier,
)
from agentic_harness_delivery.cd.integrations.signature import (
    DetachedSignatureVerifier,
    NotationGoDetachedVerifier,
    detached_signature_verifier_from_environment,
)

__all__ = [
    "CandidateDeploymentPort",
    "CandidateObserver",
    "Clock",
    "DetachedSignatureVerifier",
    "IdGenerator",
    "NotationGoDetachedVerifier",
    "PromotionAuthorizer",
    "PromotionGateEvaluator",
    "PromotionRecorder",
    "ReleaseVerifier",
    "detached_signature_verifier_from_environment",
]
