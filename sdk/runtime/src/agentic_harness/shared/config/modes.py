"""One mode vocabulary mapped onto the AWS terms (gap 3).

AgentCore policy engines take ``ENFORCE`` or ``LOG_ONLY``; policies take
``ACTIVE`` or ``LOG_ONLY``. Canary has no native AWS posture, so it is refused
rather than silently weakened or strengthened.
"""

from __future__ import annotations

from typing import Literal

from agentic_harness.shared.contracts import ImmutableSchema


class AwsControlPosture(ImmutableSchema):
    engine_mode: Literal["ENFORCE", "LOG_ONLY"]
    policy_state: Literal["ACTIVE", "LOG_ONLY"]


AWS_CONTROL_POSTURES = {
    "enforce": AwsControlPosture(engine_mode="ENFORCE", policy_state="ACTIVE"),
    "log_only": AwsControlPosture(engine_mode="LOG_ONLY", policy_state="LOG_ONLY"),
}


def aws_control_posture(mode: str) -> AwsControlPosture:
    """Map a ``ControlMode`` value; unknown or canary modes fail closed."""
    posture = AWS_CONTROL_POSTURES.get(str(mode))
    if posture is None:
        raise ValueError(f"Control mode {mode!r} has no AWS policy posture")
    return posture


__all__ = ["AWS_CONTROL_POSTURES", "AwsControlPosture", "aws_control_posture"]
