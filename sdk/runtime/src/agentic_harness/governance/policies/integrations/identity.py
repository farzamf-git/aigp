"""Identity-to-native-policy mappings without identity reimplementation."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness.governance.policies.contracts import CedarPrincipalType


@dataclass(frozen=True)
class IdentityTrafficDimensions:
    """Trusted AgentCore dimensions selected by an application's auth profile."""

    agent: str = "$.context.iam.principal"
    user: str | None = None
    user_is_trusted: bool = False

    @classmethod
    def for_gateway_authorizer(
        cls,
        authorizer_type: str,
        *,
        jwt_subject_claim: str = "sub",
        jwt_agent_claim: str = "client_id",
        source_identity_enforced: bool = False,
    ) -> IdentityTrafficDimensions:
        """Select native traffic dimensions for authenticated Gateway identity.

        ``AUTHENTICATE_ONLY`` may supply authenticated IAM request context for
        rate-limit partitioning, but it is not accepted by
        :func:`cedar_principal_type` as an authorization principal.
        """

        if authorizer_type not in {"AWS_IAM", "AUTHENTICATE_ONLY", "CUSTOM_JWT"}:
            raise ValueError(f"unsupported AgentCore Gateway authorizer type: {authorizer_type!r}")
        if authorizer_type == "CUSTOM_JWT":
            for label, claim in (
                ("jwt_subject_claim", jwt_subject_claim),
                ("jwt_agent_claim", jwt_agent_claim),
            ):
                if not claim or not claim.replace("_", "").isalnum():
                    raise ValueError(f"{label} must be a safe claim name")
            if jwt_agent_claim == jwt_subject_claim:
                raise ValueError("JWT agent and user rate-limit claims must be distinct")
            subject_dimension = f"$.context.jwt.{jwt_subject_claim}"
            agent_dimension = f"$.context.jwt.{jwt_agent_claim}"
            return cls(
                agent=agent_dimension,
                user=subject_dimension,
                user_is_trusted=True,
            )
        return cls(
            user="$.context.iam.sourceIdentity" if source_identity_enforced else None,
            user_is_trusted=source_identity_enforced,
        )


def cedar_principal_type(authorizer_type: str) -> CedarPrincipalType:
    """Map an authorizing Gateway mode to its generated Cedar principal."""

    return CedarPrincipalType.from_gateway_authorizer(authorizer_type)
