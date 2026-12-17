"""Reusable AWS SigV4 request signing with injected credential sessions."""

from __future__ import annotations

from collections.abc import Mapping

from agentic_harness.shared.identity.errors import AuthenticationError


def sign_request(
    *,
    method: str,
    url: str,
    body: bytes,
    service: str,
    region: str,
    headers: Mapping[str, str] | None = None,
    session=None,
) -> dict[str, str]:
    """Return request headers signed with temporary ambient AWS credentials."""
    from urllib.parse import urlparse

    if urlparse(url).scheme.lower() != "https":
        raise AuthenticationError("SigV4 requests require HTTPS")

    import boto3
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest

    aws_session = session or boto3.Session()
    credentials = aws_session.get_credentials()
    if credentials is None:
        raise AuthenticationError("no AWS credentials available for SigV4 signing")
    frozen = credentials.get_frozen_credentials()
    request = AWSRequest(
        method=method,
        url=url,
        data=body,
        headers={key: value for key, value in (headers or {}).items() if value is not None},
    )
    SigV4Auth(frozen, service, region).add_auth(request)
    return dict(request.headers)
