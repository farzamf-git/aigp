"""Conservative request-time token admission helpers."""

from __future__ import annotations

from decimal import Decimal


def conservative_token_upper_bound(value: str | bytes) -> Decimal:
    """Return a tokenizer-independent upper bound for ordinary request text.

    Provider tokenizers encode text as byte sequences, so UTF-8 byte length is
    deliberately conservative without importing a model-specific tokenizer in
    the request path. Empty input remains zero.
    """

    payload = value.encode("utf-8") if isinstance(value, str) else bytes(value)
    return Decimal(len(payload))


__all__ = ["conservative_token_upper_bound"]
