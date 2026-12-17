"""Normalized model-invocation failures."""


class InferenceError(RuntimeError):
    """Base model-invocation failure."""


class InferenceConfigurationError(InferenceError):
    """The selected endpoint/API/model combination is invalid."""


class InferenceTransportError(InferenceError):
    """The selected transport failed before a valid provider response."""


class InferenceProtocolError(InferenceError):
    """A provider response violated the declared inference contract."""


__all__ = [
    "InferenceConfigurationError",
    "InferenceError",
    "InferenceProtocolError",
    "InferenceTransportError",
]
