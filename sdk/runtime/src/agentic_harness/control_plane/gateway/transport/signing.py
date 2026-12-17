"""SigV4 signing seam for final AgentCore Gateway requests."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol


class RequestSigner(Protocol):
    """Callable compatible with :func:`agentic_harness.shared.identity.aws.sign_request`."""

    def __call__(
        self,
        *,
        method: str,
        url: str,
        body: bytes,
        service: str,
        region: str,
        headers: Mapping[str, str] | None = None,
        session: Any = None,
    ) -> dict[str, str]: ...


def sign_gateway_request(
    *,
    signer: RequestSigner | None,
    method: str,
    url: str,
    body: bytes,
    region: str,
    headers: Mapping[str, str],
) -> dict[str, str]:
    """Sign only after identity and trace propagation headers are complete."""

    if signer is None:
        from agentic_harness.shared.identity.aws import sign_request

        signer = sign_request
    return signer(
        method=method,
        url=url,
        body=body,
        service="bedrock-agentcore",
        region=region,
        headers=headers,
    )


__all__ = ["RequestSigner", "sign_gateway_request"]
