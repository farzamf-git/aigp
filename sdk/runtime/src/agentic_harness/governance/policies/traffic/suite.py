"""Native AgentCore target, agent, and user TPM/RPM policy composition."""

from agentic_harness.governance.policies.contracts import (
    GatewayRateLimitEntry,
    GatewayRateLimitPolicy,
    Rate,
)


def gateway_rate_limit_suite(
    *,
    target_names: tuple[str, ...],
    target_rpm: float,
    agent_rpm: float,
    user_rpm: float,
    target_tpm: float | None = None,
    agent_tpm: float | None = None,
    user_tpm: float | None = None,
    token_target_names: tuple[str, ...] = (),
    agent_dimension: str = "$.context.iam.principal",
    user_dimension: str | None,
    user_dimension_is_trusted: bool = False,
    contract_refs: tuple[str, ...] = (),
) -> tuple[GatewayRateLimitPolicy, ...]:
    """Build independent target, agent-per-target, and user-per-target buckets."""

    names = tuple(dict.fromkeys(target_names))
    token_names = set(token_target_names)
    unknown_token_targets = token_names.difference(names)
    if unknown_token_targets:
        raise ValueError(
            "token_target_names must be a subset of target_names: "
            + ", ".join(sorted(unknown_token_targets))
        )
    if not names:
        return ()
    if not user_dimension or not user_dimension_is_trusted:
        raise ValueError(
            "user rate limits require an explicitly trusted SourceIdentity or validated JWT claim"
        )
    if agent_dimension == user_dimension:
        raise ValueError("agent and user rate limits require distinct authenticated dimensions")

    def entries(identity_dimension: str | None, rpm: float, tpm: float | None):
        result = []
        for target in names:
            dimensions = {"targetName": target}
            if identity_dimension:
                dimensions[identity_dimension] = "*"
            result.append(
                GatewayRateLimitEntry(
                    dimensions=dimensions,
                    requests=Rate(rate=rpm),
                    tokens=(Rate(rate=tpm) if tpm is not None and target in token_names else None),
                )
            )
        return tuple(result)

    return (
        GatewayRateLimitPolicy(
            rate_limit_id="target-rpm-tpm",
            description="Shared capacity ceiling per gateway target",
            dimension_keys=("targetName",),
            entries=entries(None, target_rpm, target_tpm),
            target_contract_refs=contract_refs,
        ),
        GatewayRateLimitPolicy(
            rate_limit_id="agent-rpm-tpm",
            description="Independent capacity ceiling per authenticated agent and target",
            dimension_keys=("targetName", agent_dimension),
            entries=entries(agent_dimension, agent_rpm, agent_tpm),
            target_contract_refs=contract_refs,
        ),
        GatewayRateLimitPolicy(
            rate_limit_id="user-rpm-tpm",
            description="Independent capacity ceiling per initiating user and target",
            dimension_keys=("targetName", user_dimension),
            entries=entries(user_dimension, user_rpm, user_tpm),
            target_contract_refs=contract_refs,
        ),
    )
