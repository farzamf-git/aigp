"""Stable certification vocabularies."""

from enum import StrEnum


class ProbeRequirement(StrEnum):
    """Whether a probe is mandatory for the selected profile."""

    REQUIRED = "required"
    OPTIONAL = "optional"


class ProbeStatus(StrEnum):
    """Normalized terminal probe states."""

    PASS = "PASS"
    FAIL = "FAIL"
    DEGRADED = "DEGRADED"
    NOT_RUN = "NOT_RUN"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    SKIP = "SKIP"


class RunnerKind(StrEnum):
    """How a probe is executed."""

    COMMAND = "command"
    PYTHON = "python"
    ADAPTER = "adapter"


class SideEffectClass(StrEnum):
    """Maximum externally visible behavior declared by a probe."""

    NONE = "none"
    READ_ONLY = "read_only"
    AWS_MUTATION = "aws_mutation"
    MODEL = "model"
    BUSINESS = "business"


class ResourceScope(StrEnum):
    """Lifecycle scope for resources referenced by a probe."""

    NONE = "none"
    DISPOSABLE = "disposable"
    FOUNDATION = "foundation"
    EXTERNAL = "external"


class CleanupRequirement(StrEnum):
    """Cleanup obligation declared by a probe."""

    NONE = "none"
    OPTIONAL = "optional"
    REQUIRED = "required"


class FailureClass(StrEnum):
    """Failure classes used by retry and owner-routing policy."""

    VALIDATION = "validation"
    AUTHENTICATION = "authentication"
    AUTHORIZATION = "authorization"
    CONFIGURATION = "configuration"
    APPLICATION = "application"
    UNSUPPORTED = "unsupported"
    QUOTA = "quota"
    BUDGET = "budget"
    THROTTLING = "throttling"
    TRANSIENT_NETWORK = "transient_network"
    EVENTUAL_CONSISTENCY = "eventual_consistency"
    BUSINESS_SIDE_EFFECT = "business_side_effect"
    UNKNOWN = "unknown"


class AttemptDecisionKind(StrEnum):
    """Whether an operation attempt may proceed."""

    ALLOW = "allow"
    DENY = "deny"
