"""Account-level Bedrock Guardrails enforcement adapter.

The Guardrails capability owns the safety enforcement API mechanics. Gateway
chooses when to invoke this adapter for its inference path; IAM owns the
independent ``bedrock:GuardrailIdentifier`` deny.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AccountEnforcementBinding:
    """Immutable inputs for one account-level enforced guardrail."""

    guardrail_id: str
    guardrail_version: str
    model_ids: tuple[str, ...]
    system_guarding: str = "COMPREHENSIVE"
    message_guarding: str = "COMPREHENSIVE"

    def validate(self) -> None:
        if not self.guardrail_id:
            raise ValueError("account enforcement requires guardrail_id")
        if not self.guardrail_version or self.guardrail_version == "DRAFT":
            raise ValueError("account enforcement requires an immutable numbered version")
        if not self.model_ids:
            raise ValueError("account enforcement requires at least one model")
        guarding_modes = {"SELECTIVE", "COMPREHENSIVE"}
        if self.system_guarding not in guarding_modes:
            raise ValueError("system_guarding must be SELECTIVE or COMPREHENSIVE")
        if self.message_guarding not in guarding_modes:
            raise ValueError("message_guarding must be SELECTIVE or COMPREHENSIVE")


def list_account_enforcements(client) -> list[dict[str, Any]]:
    """List enforced configurations using the SDK paginator."""

    paginator = client.get_paginator("list_enforced_guardrails_configuration")
    return [item for page in paginator.paginate() for item in (page.get("guardrailsConfig") or [])]


def account_enforcement_matches(
    configuration: dict[str, Any],
    binding: AccountEnforcementBinding,
) -> bool:
    """Return whether a documented flat list result belongs to ``binding``."""

    return (
        configuration.get("guardrailId") == binding.guardrail_id
        and str(configuration.get("guardrailVersion")) == binding.guardrail_version
    )


def converge_account_enforcement(
    client,
    binding: AccountEnforcementBinding,
    *,
    allow_takeover: bool = False,
) -> str:
    """Create or update an owned account-enforcement configuration.

    Account enforcement is a regional account singleton. Reusable consumers
    must never silently replace another application's guardrail.
    """

    binding.validate()
    existing = list_account_enforcements(client)
    if len(existing) > 1:
        raise RuntimeError("multiple account-enforced guardrail configurations were returned")
    current = existing[0] if existing else None
    existing_id = current.get("configId") if current else None
    if current:
        same_owner = account_enforcement_matches(current, binding)
        if not same_owner and not allow_takeover:
            raise RuntimeError(
                "account-enforced guardrail singleton belongs to another guardrail/version"
            )
    kwargs: dict[str, Any] = {
        "guardrailInferenceConfig": {
            "guardrailIdentifier": binding.guardrail_id,
            "guardrailVersion": binding.guardrail_version,
            "selectiveContentGuarding": {
                "system": binding.system_guarding,
                "messages": binding.message_guarding,
            },
            "modelEnforcement": {
                "includedModels": list(dict.fromkeys(binding.model_ids)),
                "excludedModels": [],
            },
        }
    }
    if existing_id:
        kwargs["configId"] = existing_id
    response = client.put_enforced_guardrail_configuration(**kwargs)
    config_id = response.get("configId") or existing_id
    if not config_id:
        raise RuntimeError("PutEnforcedGuardrailConfiguration returned no configId")
    return config_id


def delete_account_enforcement(
    client,
    config_id: str,
    *,
    expected: AccountEnforcementBinding,
) -> None:
    """Delete one exact configuration after re-verifying Guardrail ownership."""

    if not config_id:
        raise ValueError("config_id must not be empty")
    if not expected.guardrail_id:
        raise ValueError("account enforcement ownership requires guardrail_id")
    if not expected.guardrail_version or expected.guardrail_version == "DRAFT":
        raise ValueError("account enforcement ownership requires an immutable numbered version")
    matches = [
        item for item in list_account_enforcements(client) if item.get("configId") == config_id
    ]
    if not matches:
        return
    if not account_enforcement_matches(matches[0], expected):
        raise RuntimeError(
            "refusing to delete an account-enforced configuration owned by another guardrail"
        )
    client.delete_enforced_guardrail_configuration(configId=config_id)


__all__ = [
    "AccountEnforcementBinding",
    "account_enforcement_matches",
    "converge_account_enforcement",
    "delete_account_enforcement",
    "list_account_enforcements",
]
