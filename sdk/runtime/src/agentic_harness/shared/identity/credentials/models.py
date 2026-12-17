"""Secret-bearing credential results kept inside trusted adapters."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class WorkloadAccessToken:
    """A minted workload access token used as an OBO subject/actor token."""

    token: str
    workload_name: str
    on_behalf_of_user: bool


@dataclass(frozen=True, slots=True)
class ResourceOauth2Token:
    """A downstream OAuth2 resource token or consent continuation."""

    access_token: str | None
    session_status: str | None
    authorization_url: str | None
    session_uri: str | None


@dataclass(frozen=True, slots=True)
class OutboundWebIdentityToken:
    """Short-lived AWS-issued OIDC token for an allowlisted external audience."""

    token: str
    expiration: object
    audience: str
    issuer_identifier: str


__all__ = ["OutboundWebIdentityToken", "ResourceOauth2Token", "WorkloadAccessToken"]
