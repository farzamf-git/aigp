"""Native AgentCore Gateway binding for Managed Knowledge Bases."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from agentic_harness.execution.rag.providers.bedrock_managed.models import (
    BedrockManagedKnowledgeBaseConfig,
)

_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
_CONNECTOR_VERSION = re.compile(r"^\d+\.\d+\.\d+$")


@dataclass(frozen=True, slots=True)
class ManagedKnowledgeBaseGatewayBinding:
    """Desired native connector binding with protected provider parameters."""

    connector_id: str
    connector_version: str
    configuration_name: str
    target_name: str
    provider: BedrockManagedKnowledgeBaseConfig
    number_of_results: int = 5

    def __post_init__(self) -> None:
        if not self.connector_id.strip():
            raise ValueError("connector id is required")
        if not _CONNECTOR_VERSION.fullmatch(self.connector_version):
            raise ValueError("connector_version must use MAJOR.MINOR.PATCH")
        if not _NAME.fullmatch(self.configuration_name):
            raise ValueError("configuration_name must be a portable Gateway connector name")
        if not _NAME.fullmatch(self.target_name):
            raise ValueError("target_name must be a portable Gateway target name")
        if not 1 <= self.number_of_results <= self.provider.maximum_results:
            raise ValueError("number_of_results exceeds the provider result bound")

    def target_configuration(self) -> dict[str, Any]:
        """Return the current SDK shape for a Retrieve-only native connector."""

        managed_search: dict[str, Any] = {
            "numberOfResults": self.number_of_results,
            "rerankingModelType": self.provider.reranking_mode.value,
        }
        parameter_values: dict[str, Any] = {
            "knowledgeBaseId": self.provider.knowledge_base_id,
            "retrievalConfiguration": {"managedSearchConfiguration": managed_search},
        }
        return {
            "mcp": {
                "connector": {
                    "source": {
                        "connectorId": self.connector_id,
                        "version": self.connector_version,
                    },
                    "enabled": ["Retrieve"],
                    "configurations": [
                        {
                            "name": self.configuration_name,
                            "description": "Governed Retrieve-only managed knowledge base binding",
                            "parameterValues": parameter_values,
                            "parameterOverrides": [
                                {
                                    "path": "$.userContext",
                                    "visible": self.provider.require_user_context,
                                    "description": (
                                        "Calling application supplies verified user context; "
                                        "the model must not construct this value"
                                    ),
                                },
                                {
                                    "path": "$.retrievalQuery.text",
                                    "visible": True,
                                    "description": "Caller query validated by the shared interceptor",
                                },
                            ],
                        }
                    ],
                }
            }
        }

    def create_target_request(self, *, gateway_identifier: str) -> dict[str, Any]:
        """Return a provider-owned request fragment for Gateway target creation."""

        if not gateway_identifier.strip():
            raise ValueError("gateway_identifier is required")
        return {
            "gatewayIdentifier": gateway_identifier,
            "name": self.target_name,
            "description": "Governed Bedrock Managed Knowledge Base retrieval",
            "targetConfiguration": self.target_configuration(),
            "credentialProviderConfigurations": [
                {
                    "credentialProviderType": "GATEWAY_IAM_ROLE",
                }
            ],
        }
