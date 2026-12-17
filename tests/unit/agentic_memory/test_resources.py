"""AgentCore strategy/resource specs and botocore request-shape validation."""

import pytest
from botocore.session import Session
from botocore.validate import ParamValidator
from pydantic import ValidationError

from agentic_harness.execution.memory import (
    CustomMemoryStrategySpec,
    CustomStrategyConfiguration,
    EpisodicMemoryStrategySpec,
    EpisodicOverride,
    EpisodicReflectionOverride,
    EpisodicReflectionSpec,
    ExtractionTrigger,
    ExtractionType,
    IndexedMetadataKey,
    KinesisContentLevel,
    KinesisStreamDelivery,
    LlmExtractionConfig,
    MemoryRecordSchema,
    MemoryResourceSpec,
    MetadataSchemaEntry,
    MetadataValueType,
    NamespaceKeySpec,
    NamespaceTemplate,
    PromptModelOverride,
    SelfManagedConfiguration,
    SemanticMemoryStrategySpec,
    SemanticOverride,
    StringValidation,
    SummaryMemoryStrategySpec,
    TriggerKind,
    UserPreferenceMemoryStrategySpec,
    serialize_memory_resource,
)


def _assert_valid(service: str, operation: str, request: dict) -> None:
    model = Session().get_service_model(service)
    shape = model.operation_model(operation).input_shape
    report = ParamValidator().validate(request, shape)
    assert not report.has_errors(), report.generate_report()


def _schema() -> MemoryRecordSchema:
    return MemoryRecordSchema(
        metadata=(
            MetadataSchemaEntry(
                key="category",
                value_type=MetadataValueType.STRING,
                extraction_type=ExtractionType.LLM_INFERRED,
                extraction=LlmExtractionConfig(
                    definition="The verified category",
                    instruction="Use one approved category.",
                    string_validation=StringValidation(
                        allowed_values=("shipping", "billing"),
                    ),
                ),
            ),
        )
    )


def test_create_memory_serializer_supports_every_strategy_and_resource_option():
    template = NamespaceTemplate(template="/tenants/{tenant}/actors/{actor}/facts")
    model_override = PromptModelOverride(
        model_id="anthropic.claude-model",
        append_to_prompt="Use only verified events.",
    )
    spec = MemoryResourceSpec(
        name="ReusableMemory",
        description="All supported reusable strategies",
        event_expiry_days=14,
        encryption_key_arn="arn:aws:kms:us-east-1:123456789012:key/example",
        execution_role_arn="arn:aws:iam::123456789012:role/AgentCoreMemoryRole",
        strategies=(
            SemanticMemoryStrategySpec(
                name="semanticFacts",
                namespace_templates=(template,),
                record_schema=_schema(),
            ),
            SummaryMemoryStrategySpec(
                name="sessionSummary",
                namespaces=("/shared/summaries",),
            ),
            UserPreferenceMemoryStrategySpec(
                name="preferences",
                namespaces=("/shared/preferences",),
            ),
            EpisodicMemoryStrategySpec(
                name="episodes",
                namespaces=("/shared/episodic/episodes",),
                reflection=EpisodicReflectionSpec(
                    namespaces=("/shared/episodic",),
                    record_schema=_schema(),
                ),
            ),
            CustomMemoryStrategySpec(
                name="customEpisode",
                namespaces=("/shared/custom",),
                configuration=CustomStrategyConfiguration(
                    episodic=EpisodicOverride(
                        extraction=model_override,
                        consolidation=model_override,
                        reflection=EpisodicReflectionOverride(
                            model_id=model_override.model_id,
                            append_to_prompt=model_override.append_to_prompt,
                            namespaces=("/shared/custom-reflections",),
                            record_schema=_schema(),
                        ),
                    )
                ),
            ),
        ),
        indexed_keys=(
            IndexedMetadataKey(
                key="policy_version",
                value_type=MetadataValueType.STRING,
            ),
        ),
        namespace_keys=(
            NamespaceKeySpec(key="tenant", regex_pattern="[a-z0-9-]+"),
            NamespaceKeySpec(key="actor", regex_pattern="[a-z0-9-]+"),
        ),
        stream_delivery=KinesisStreamDelivery(
            data_stream_arn=("arn:aws:kinesis:us-east-1:123456789012:stream/memory-records"),
            content_level=KinesisContentLevel.METADATA_ONLY,
        ),
        tags={"module": "agentic-memory"},
    )
    request = serialize_memory_resource(spec)

    assert [next(iter(item)) for item in request["memoryStrategies"]] == [
        "semanticMemoryStrategy",
        "summaryMemoryStrategy",
        "userPreferenceMemoryStrategy",
        "episodicMemoryStrategy",
        "customMemoryStrategy",
    ]
    assert request["streamDeliveryResources"]["resources"][0]["kinesis"][
        "contentConfigurations"
    ] == [{"type": "MEMORY_RECORDS", "level": "METADATA_ONLY"}]
    _assert_valid("bedrock-agentcore-control", "CreateMemory", request)


def test_episodic_reflection_namespace_must_be_same_or_parent() -> None:
    valid = EpisodicMemoryStrategySpec(
        name="episodes",
        namespaces=("/agents/supervisor/episodic/episodes/",),
        reflection=EpisodicReflectionSpec(namespaces=("/agents/supervisor/episodic/",)),
    )
    assert valid.reflection is not None

    with pytest.raises(ValidationError, match="hierarchical prefix"):
        EpisodicMemoryStrategySpec(
            name="episodes",
            namespaces=("/agents/supervisor/episodes/",),
            reflection=EpisodicReflectionSpec(namespaces=("/agents/supervisor/reflections/",)),
        )


def test_self_managed_custom_strategy_serializes_exact_request_shape():
    spec = MemoryResourceSpec(
        name="SelfManagedMemory",
        event_expiry_days=7,
        execution_role_arn="arn:aws:iam::123456789012:role/AgentCoreMemoryRole",
        strategies=(
            CustomMemoryStrategySpec(
                name="selfManaged",
                namespaces=("/shared/custom",),
                configuration=CustomStrategyConfiguration(
                    self_managed=SelfManagedConfiguration(
                        topic_arn="arn:aws:sns:us-east-1:123456789012:memory-extraction",
                        payload_delivery_bucket="memory-extraction-payloads",
                        triggers=(
                            ExtractionTrigger(kind=TriggerKind.MESSAGE, threshold=10),
                            ExtractionTrigger(kind=TriggerKind.TOKEN, threshold=5000),
                        ),
                        historical_context_window_size=20,
                    )
                ),
            ),
        ),
    )
    request = serialize_memory_resource(spec)
    configuration = request["memoryStrategies"][0]["customMemoryStrategy"]["configuration"]
    assert "selfManagedConfiguration" in configuration
    _assert_valid("bedrock-agentcore-control", "CreateMemory", request)


def test_semantic_custom_strategy_is_first_class():
    spec = CustomMemoryStrategySpec(
        name="customSemantic",
        namespaces=("/shared/custom",),
        configuration=CustomStrategyConfiguration(
            semantic=SemanticOverride(
                extraction=PromptModelOverride(
                    model_id="model-id",
                    append_to_prompt="Extract facts.",
                )
            )
        ),
    )
    resource = serialize_memory_resource(
        MemoryResourceSpec(name="CustomSemantic", event_expiry_days=3, strategies=(spec,))
    )
    assert resource["memoryStrategies"][0]["customMemoryStrategy"]["configuration"] == {
        "semanticOverride": {
            "extraction": {
                "appendToPrompt": "Extract facts.",
                "modelId": "model-id",
            }
        }
    }
    _assert_valid("bedrock-agentcore-control", "CreateMemory", resource)
