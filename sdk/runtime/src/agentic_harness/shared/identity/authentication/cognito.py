"""The one Cognito recipe: every Cognito fact a consumer needs, derived from the issuer URL alone.

Callers never parse the Region or the pool ID themselves (plan WP CON-1, F4.1). The issuer is
published in full (SSM) so sibling repositories read it instead of rebuilding it.
"""

from __future__ import annotations

import json
import re
from typing import NamedTuple

from agentic_harness.shared.identity.errors import AuthenticationError

# shortcut: the commercial `aws` partition only (amazonaws.com), upgrade when a China or GovCloud pool exists.
_ISSUER = re.compile(
    r"https://cognito-idp\.(?P<region>[a-z]{2}(?:-[a-z]+)+-[0-9]+)\.amazonaws\.com"
    r"/(?P<pool_id>(?P=region)_[A-Za-z0-9]+)"
)
_ACCOUNT = re.compile(r"[0-9]{12}")
_DOMAIN_PREFIX = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


class CognitoPool(NamedTuple):
    region: str
    pool_id: str
    issuer: str
    # The issuer does not carry the account, so the ARN is known only when the caller gives it.
    arn: str | None


def cognito_pool(issuer: str, *, account_id: str | None = None) -> CognitoPool:
    """Region and pool ID from an exact Cognito issuer; a malformed or cross-Region issuer is refused."""
    match = _ISSUER.fullmatch(issuer or "")
    if match is None:
        raise ValueError("Not an exact Cognito issuer: https://cognito-idp.<region>.amazonaws.com/<region>_<id>")
    if account_id is not None and _ACCOUNT.fullmatch(account_id) is None:
        raise ValueError("Cognito pool ARN requires a 12-digit account ID")
    region, pool_id = match["region"], match["pool_id"]
    arn = f"arn:aws:cognito-idp:{region}:{account_id}:userpool/{pool_id}" if account_id else None
    return CognitoPool(region, pool_id, issuer, arn)


def jwks_url(issuer: str) -> str:
    return f"{cognito_pool(issuer).issuer}/.well-known/jwks.json"


def hosted_ui_origin(issuer: str, domain_prefix: str) -> str:
    """Origin of the Cognito-hosted login domain in the pool's own Region."""
    if _DOMAIN_PREFIX.fullmatch(domain_prefix or "") is None:
        raise ValueError("Cognito domain prefix is invalid")
    return f"https://{domain_prefix}.auth.{cognito_pool(issuer).region}.amazoncognito.com"


def csp_origins(issuer: str, domain_prefix: str) -> dict[str, tuple[str, ...]]:
    """CSP origins for a browser that signs in on the hosted UI and calls the issuer."""
    login = hosted_ui_origin(issuer, domain_prefix)
    return {
        "connect-src": (f"https://cognito-idp.{cognito_pool(issuer).region}.amazonaws.com", login),
        "frame-src": (login,),
    }


def claim_values(value: object) -> tuple[str, ...]:
    """Parse a space- or comma-separated scope or audience claim, a JSON list text, or a list."""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, list):
                return tuple(str(item) for item in parsed)
        if stripped.startswith("[") and stripped.endswith("]"):
            stripped = stripped[1:-1]
        return tuple(item for item in stripped.replace(",", " ").split() if item)
    if isinstance(value, list):
        return tuple(str(item) for item in value)
    return ()


def gateway_group_claim(value: object) -> object:
    """Adapt unquoted Gateway arrays; Cognito group names cannot contain spaces."""
    if not isinstance(value, str):
        return value
    normalized = value.strip()
    if not (normalized.startswith("[") and normalized.endswith("]")):
        return value
    try:
        json.loads(normalized)
    except json.JSONDecodeError:
        pass
    else:
        # Keep JSON types intact so the SDK rejects malformed role arrays.
        return value
    inner = normalized[1:-1].strip()
    if "[" in inner or "]" in inner:
        raise AuthenticationError("OIDC Cognito group claim is invalid")
    # Gateway uses spaces between unquoted values. Commas and quotes can be
    # literal name characters; stripping them could turn an unmapped group
    # such as "other,Admin" or "'Admin'" into mapped Administrator authority.
    return inner.split()


__all__ = [
    "CognitoPool",
    "claim_values",
    "cognito_pool",
    "csp_origins",
    "gateway_group_claim",
    "hosted_ui_origin",
    "jwks_url",
]
