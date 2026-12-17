"""First-class AgentCore Memory resource and strategy specifications.

Serializers intentionally emit boto3's exact lower-camel request keys. Tests
validate these mappings against the installed botocore service model.
"""

from __future__ import annotations

import re
import uuid
from enum import StrEnum
from typing import Any

from pydantic import Field, model_validator

from agentic_harness.execution.memory.tenancy.namespaces import (
    NamespaceTemplate,
    validate_namespace,
)
from agentic_harness.shared.contracts import ImmutableSchema


class MetadataValueType(StrEnum):
    """Types supported by AgentCore indexed and record metadata schemas."""

    STRING = "STRING"
    STRING_LIST = "STRINGLIST"
    NUMBER = "NUMBER"


class ExtractionType(StrEnum):
    """How AgentCore derives a metadata field."""

    LLM_INFERRED = "LLM_INFERRED"
    STRICTLY_CONSISTENT = "STRICTLY_CONSISTENT"


class StringValidation(ImmutableSchema):
    """Allowed values for an inferred string metadata field."""

    allowed_values: tuple[str, ...] = Field(min_length=1, max_length=10)


class StringListValidation(ImmutableSchema):
    """Constraints for an inferred string-list metadata field."""

    allowed_values: tuple[str, ...] = Field(default=(), max_length=10)
    max_items: int | None = Field(default=None, ge=1, le=5)


class NumberValidation(ImmutableSchema):
    """Inclusive bounds for an inferred numeric metadata field."""

    minimum: float | None = None
    maximum: float | None = None

    @model_validator(mode="after")
    def _ordered(self) -> NumberValidation:
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("number validation minimum must not exceed maximum")
        return self


class LlmExtractionConfig(ImmutableSchema):
    """Instruction and validation for LLM-derived record metadata."""

    definition: str = Field(min_length=1, max_length=1000)
    instruction: str | None = Field(default=None, min_length=1, max_length=1000)
    string_validation: StringValidation | None = None
    string_list_validation: StringListValidation | None = None
    number_validation: NumberValidation | None = None

    @model_validator(mode="after")
    def _one_validation(self) -> LlmExtractionConfig:
        configured = sum(
            value is not None
            for value in (
                self.string_validation,
                self.string_list_validation,
                self.number_validation,
            )
        )
        if configured > 1:
            raise ValueError("only one metadata validation type may be configured")
        return self


class MetadataSchemaEntry(ImmutableSchema):
    """One metadata field generated for records under a memory strategy."""

    key: str = Field(min_length=1, max_length=128)
    value_type: MetadataValueType | None = None
    extraction_type: ExtractionType | None = None
    extraction: LlmExtractionConfig | None = None

    @model_validator(mode="after")
    def _extraction_contract(self) -> MetadataSchemaEntry:
        if self.extraction is not None and self.extraction_type != ExtractionType.LLM_INFERRED:
            raise ValueError("LLM extraction config requires extraction_type=LLM_INFERRED")
        return self


class MemoryRecordSchema(ImmutableSchema):
    """Schema for metadata attached to records produced by a strategy."""

    metadata: tuple[MetadataSchemaEntry, ...] = Field(default=(), max_length=20)


class IndexedMetadataKey(ImmutableSchema):
    """A metadata key indexed for retrieval filters."""

    key: str = Field(min_length=1, max_length=128)
    value_type: MetadataValueType


class NamespaceKeySpec(ImmutableSchema):
    """A resource-level variable accepted by namespace templates."""

    key: str = Field(min_length=1, max_length=32, pattern=r"^[a-z][a-z0-9]*$")
    allowed_values: tuple[str, ...] = Field(default=(), max_length=10)
    regex_pattern: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def _validate_key(self) -> NamespaceKeySpec:
        if self.key in {"memoryStrategyId", "actorId", "sessionId"}:
            raise ValueError("reserved AgentCore namespace key")
        if self.allowed_values and any(
            len(value) > 64 or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", value)
            for value in self.allowed_values
        ):
            raise ValueError("invalid namespace allowed value")
        if self.regex_pattern is not None:
            re.compile(self.regex_pattern)
        return self


class KinesisContentLevel(StrEnum):
    """Content detail delivered to a Kinesis memory stream."""

    METADATA_ONLY = "METADATA_ONLY"
    FULL_CONTENT = "FULL_CONTENT"


class KinesisStreamDelivery(ImmutableSchema):
    """AgentCore Memory record delivery to one Kinesis data stream."""

    data_stream_arn: str = Field(min_length=1)
    content_level: KinesisContentLevel = KinesisContentLevel.METADATA_ONLY


class StrategySpec(ImmutableSchema):
    """Shared fields for all managed AgentCore memory strategies."""

    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,47}$")
    description: str | None = Field(default=None, min_length=1, max_length=4096)
    namespaces: tuple[str, ...] = Field(default=(), max_length=1)
    namespace_templates: tuple[NamespaceTemplate, ...] = Field(default=(), max_length=1)
    record_schema: MemoryRecordSchema | None = None

    @model_validator(mode="after")
    def _namespace_selector(self) -> StrategySpec:
        if bool(self.namespaces) == bool(self.namespace_templates):
            raise ValueError("configure exactly one namespace or namespace template")
        for namespace in self.namespaces:
            validate_namespace(namespace)
        return self


class SemanticMemoryStrategySpec(StrategySpec):
    """Semantic facts and knowledge extracted across sessions."""


class SummaryMemoryStrategySpec(StrategySpec):
    """Continuously consolidated summaries of session history."""


class UserPreferenceMemoryStrategySpec(StrategySpec):
    """Stable user preferences and personalization signals."""


class EpisodicReflectionSpec(ImmutableSchema):
    """Namespace and schema for generalized reflections from episodes."""

    namespaces: tuple[str, ...] = Field(default=(), max_length=1)
    namespace_templates: tuple[NamespaceTemplate, ...] = Field(default=(), max_length=1)
    record_schema: MemoryRecordSchema | None = None

    @model_validator(mode="after")
    def _namespace_selector(self) -> EpisodicReflectionSpec:
        if bool(self.namespaces) == bool(self.namespace_templates):
            raise ValueError("configure exactly one reflection namespace or namespace template")
        for namespace in self.namespaces:
            validate_namespace(namespace)
        return self


class EpisodicMemoryStrategySpec(StrategySpec):
    """Episodes plus optional reflection records for experiential learning."""

    reflection: EpisodicReflectionSpec | None = None

    @model_validator(mode="after")
    def _reflection_namespace_is_parent(self) -> EpisodicMemoryStrategySpec:
        if self.reflection is None:
            return self
        episode_namespace = (
            self.namespaces[0] if self.namespaces else self.namespace_templates[0].template
        )
        reflection_namespace = (
            self.reflection.namespaces[0]
            if self.reflection.namespaces
            else self.reflection.namespace_templates[0].template
        )
        episode_path = f"{episode_namespace.rstrip('/')}/"
        reflection_path = f"{reflection_namespace.rstrip('/')}/"
        if not episode_path.startswith(reflection_path):
            raise ValueError(
                "reflection namespace must equal or be a hierarchical prefix "
                "of the episodic namespace"
            )
        return self


class PromptModelOverride(ImmutableSchema):
    """Model and prompt suffix used by a managed custom override."""

    model_id: str = Field(min_length=1)
    append_to_prompt: str = Field(min_length=1, max_length=30_000)


class EpisodicReflectionOverride(PromptModelOverride):
    """Custom episodic reflection override with an optional output namespace."""

    namespaces: tuple[str, ...] = Field(default=(), max_length=1)
    namespace_templates: tuple[NamespaceTemplate, ...] = Field(default=(), max_length=1)
    record_schema: MemoryRecordSchema | None = None

    @model_validator(mode="after")
    def _namespace_selector(self) -> EpisodicReflectionOverride:
        if self.namespaces and self.namespace_templates:
            raise ValueError("configure reflection namespaces or templates, not both")
        for namespace in self.namespaces:
            validate_namespace(namespace)
        return self


class SemanticOverride(ImmutableSchema):
    """Custom semantic extraction and/or consolidation."""

    extraction: PromptModelOverride | None = None
    consolidation: PromptModelOverride | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> SemanticOverride:
        if self.extraction is None and self.consolidation is None:
            raise ValueError("semantic override requires extraction or consolidation")
        return self


class SummaryOverride(ImmutableSchema):
    """Custom summary consolidation."""

    consolidation: PromptModelOverride


class UserPreferenceOverride(ImmutableSchema):
    """Custom preference extraction and/or consolidation."""

    extraction: PromptModelOverride | None = None
    consolidation: PromptModelOverride | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> UserPreferenceOverride:
        if self.extraction is None and self.consolidation is None:
            raise ValueError("user preference override requires extraction or consolidation")
        return self


class EpisodicOverride(ImmutableSchema):
    """Custom episode extraction, consolidation, and/or reflection."""

    extraction: PromptModelOverride | None = None
    consolidation: PromptModelOverride | None = None
    reflection: EpisodicReflectionOverride | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> EpisodicOverride:
        if self.extraction is None and self.consolidation is None and self.reflection is None:
            raise ValueError("episodic override requires at least one phase")
        return self


class TriggerKind(StrEnum):
    """Self-managed extraction trigger kind."""

    MESSAGE = "message"
    TOKEN = "token"
    IDLE_TIME = "idle_time"


class ExtractionTrigger(ImmutableSchema):
    """One self-managed memory extraction trigger."""

    kind: TriggerKind
    threshold: int

    @model_validator(mode="after")
    def _bounds(self) -> ExtractionTrigger:
        bounds = {
            TriggerKind.MESSAGE: (1, 50),
            TriggerKind.TOKEN: (100, 500_000),
            TriggerKind.IDLE_TIME: (10, 3000),
        }
        minimum, maximum = bounds[self.kind]
        if not minimum <= self.threshold <= maximum:
            raise ValueError(f"{self.kind} trigger must be between {minimum} and {maximum}")
        return self


class SelfManagedConfiguration(ImmutableSchema):
    """Asynchronous extraction delegated through SNS and S3."""

    topic_arn: str = Field(min_length=1)
    payload_delivery_bucket: str = Field(min_length=3)
    triggers: tuple[ExtractionTrigger, ...] = Field(min_length=1)
    historical_context_window_size: int = Field(default=0, ge=0, le=50)


class CustomStrategyConfiguration(ImmutableSchema):
    """Exactly one AgentCore custom strategy implementation family."""

    semantic: SemanticOverride | None = None
    summary: SummaryOverride | None = None
    user_preference: UserPreferenceOverride | None = None
    episodic: EpisodicOverride | None = None
    self_managed: SelfManagedConfiguration | None = None

    @model_validator(mode="after")
    def _one_family(self) -> CustomStrategyConfiguration:
        configured = sum(
            value is not None
            for value in (
                self.semantic,
                self.summary,
                self.user_preference,
                self.episodic,
                self.self_managed,
            )
        )
        if configured != 1:
            raise ValueError("custom strategy requires exactly one configuration family")
        return self


class CustomMemoryStrategySpec(StrategySpec):
    """A prompt/model override or self-managed AgentCore memory strategy."""

    configuration: CustomStrategyConfiguration


MemoryStrategySpec = (
    SemanticMemoryStrategySpec
    | SummaryMemoryStrategySpec
    | UserPreferenceMemoryStrategySpec
    | EpisodicMemoryStrategySpec
    | CustomMemoryStrategySpec
)


class MemoryResourceSpec(ImmutableSchema):
    """Declarative AgentCore Memory control-plane resource."""

    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,47}$")
    event_expiry_days: int = Field(ge=3, le=365)
    description: str | None = Field(default=None, min_length=1, max_length=4096)
    encryption_key_arn: str | None = None
    execution_role_arn: str | None = None
    strategies: tuple[MemoryStrategySpec, ...] = ()
    indexed_keys: tuple[IndexedMetadataKey, ...] = Field(default=(), max_length=10)
    namespace_keys: tuple[NamespaceKeySpec, ...] = Field(default=(), max_length=5)
    stream_delivery: KinesisStreamDelivery | None = None
    tags: dict[str, str] = Field(default_factory=dict)
    client_token: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _resource_constraints(self) -> MemoryResourceSpec:
        names = [strategy.name for strategy in self.strategies]
        if len(names) != len(set(names)):
            raise ValueError("memory strategy names must be unique")
        indexed = [entry.key for entry in self.indexed_keys]
        if len(indexed) != len(set(indexed)):
            raise ValueError("indexed metadata keys must be unique")
        namespace_keys = {entry.key for entry in self.namespace_keys}
        referenced = {
            variable
            for strategy in self.strategies
            for template in strategy.namespace_templates
            for variable in template.variables
        }
        missing = referenced - namespace_keys
        if missing:
            raise ValueError(f"namespace templates reference undeclared keys: {sorted(missing)}")
        if self.stream_delivery is not None and not self.execution_role_arn:
            raise ValueError("stream delivery requires an AgentCore memory execution role")
        return self


def _serialize_record_schema(schema: MemoryRecordSchema | None) -> dict[str, Any] | None:
    if schema is None or not schema.metadata:
        return None
    entries: list[dict[str, Any]] = []
    for field in schema.metadata:
        item: dict[str, Any] = {"key": field.key}
        if field.value_type is not None:
            item["type"] = field.value_type.value
        if field.extraction_type is not None:
            item["extractionType"] = field.extraction_type.value
        if field.extraction is not None:
            llm: dict[str, Any] = {"definition": field.extraction.definition}
            if field.extraction.instruction is not None:
                llm["llmExtractionInstruction"] = field.extraction.instruction
            validation: dict[str, Any] = {}
            if field.extraction.string_validation is not None:
                validation["stringValidation"] = {
                    "allowedValues": list(field.extraction.string_validation.allowed_values)
                }
            if field.extraction.string_list_validation is not None:
                string_list: dict[str, Any] = {}
                if field.extraction.string_list_validation.allowed_values:
                    string_list["allowedValues"] = list(
                        field.extraction.string_list_validation.allowed_values
                    )
                if field.extraction.string_list_validation.max_items is not None:
                    string_list["maxItems"] = field.extraction.string_list_validation.max_items
                validation["stringListValidation"] = string_list
            if field.extraction.number_validation is not None:
                number: dict[str, Any] = {}
                if field.extraction.number_validation.minimum is not None:
                    number["minValue"] = field.extraction.number_validation.minimum
                if field.extraction.number_validation.maximum is not None:
                    number["maxValue"] = field.extraction.number_validation.maximum
                validation["numberValidation"] = number
            if validation:
                llm["validation"] = validation
            item["extractionConfig"] = {"llmExtractionConfig": llm}
        entries.append(item)
    return {"metadataSchema": entries}


def _namespace_fields(spec: Any) -> dict[str, Any]:
    if spec.namespaces:
        return {"namespaces": list(spec.namespaces)}
    return {
        "namespaceTemplates": [template.template for template in spec.namespace_templates],
    }


def _serialize_override(value: PromptModelOverride) -> dict[str, Any]:
    return {"appendToPrompt": value.append_to_prompt, "modelId": value.model_id}


def _serialize_custom_configuration(config: CustomStrategyConfiguration) -> dict[str, Any]:
    if config.semantic is not None:
        value: dict[str, Any] = {}
        if config.semantic.extraction:
            value["extraction"] = _serialize_override(config.semantic.extraction)
        if config.semantic.consolidation:
            value["consolidation"] = _serialize_override(config.semantic.consolidation)
        return {"semanticOverride": value}
    if config.summary is not None:
        return {
            "summaryOverride": {"consolidation": _serialize_override(config.summary.consolidation)}
        }
    if config.user_preference is not None:
        value = {}
        if config.user_preference.extraction:
            value["extraction"] = _serialize_override(config.user_preference.extraction)
        if config.user_preference.consolidation:
            value["consolidation"] = _serialize_override(config.user_preference.consolidation)
        return {"userPreferenceOverride": value}
    if config.episodic is not None:
        value = {}
        if config.episodic.extraction:
            value["extraction"] = _serialize_override(config.episodic.extraction)
        if config.episodic.consolidation:
            value["consolidation"] = _serialize_override(config.episodic.consolidation)
        if config.episodic.reflection:
            reflection = _serialize_override(config.episodic.reflection)
            reflection.update(_namespace_fields(config.episodic.reflection))
            schema = _serialize_record_schema(config.episodic.reflection.record_schema)
            if schema:
                reflection["memoryRecordSchema"] = schema
            value["reflection"] = reflection
        return {"episodicOverride": value}
    assert config.self_managed is not None
    triggers: list[dict[str, Any]] = []
    for trigger in config.self_managed.triggers:
        if trigger.kind == TriggerKind.MESSAGE:
            triggers.append({"messageBasedTrigger": {"messageCount": trigger.threshold}})
        elif trigger.kind == TriggerKind.TOKEN:
            triggers.append({"tokenBasedTrigger": {"tokenCount": trigger.threshold}})
        else:
            triggers.append({"timeBasedTrigger": {"idleSessionTimeout": trigger.threshold}})
    return {
        "selfManagedConfiguration": {
            "triggerConditions": triggers,
            "invocationConfiguration": {
                "topicArn": config.self_managed.topic_arn,
                "payloadDeliveryBucketName": config.self_managed.payload_delivery_bucket,
            },
            "historicalContextWindowSize": config.self_managed.historical_context_window_size,
        }
    }


def serialize_strategy(strategy: MemoryStrategySpec) -> dict[str, Any]:
    """Serialize one strategy union member for ``CreateMemory``."""
    common: dict[str, Any] = {"name": strategy.name, **_namespace_fields(strategy)}
    if strategy.description is not None:
        common["description"] = strategy.description
    schema = _serialize_record_schema(strategy.record_schema)
    if schema:
        common["memoryRecordSchema"] = schema
    if isinstance(strategy, SemanticMemoryStrategySpec):
        return {"semanticMemoryStrategy": common}
    if isinstance(strategy, SummaryMemoryStrategySpec):
        return {"summaryMemoryStrategy": common}
    if isinstance(strategy, UserPreferenceMemoryStrategySpec):
        return {"userPreferenceMemoryStrategy": common}
    if isinstance(strategy, EpisodicMemoryStrategySpec):
        if strategy.reflection is not None:
            reflection = _namespace_fields(strategy.reflection)
            reflection_schema = _serialize_record_schema(strategy.reflection.record_schema)
            if reflection_schema:
                reflection["memoryRecordSchema"] = reflection_schema
            common["reflectionConfiguration"] = reflection
        return {"episodicMemoryStrategy": common}
    common["configuration"] = _serialize_custom_configuration(strategy.configuration)
    return {"customMemoryStrategy": common}


def serialize_memory_resource(spec: MemoryResourceSpec) -> dict[str, Any]:
    """Serialize an exact boto3 ``create_memory`` request."""
    request: dict[str, Any] = {
        "name": spec.name,
        "eventExpiryDuration": spec.event_expiry_days,
        "clientToken": spec.client_token
        or str(uuid.uuid5(uuid.NAMESPACE_URL, f"agentic-memory:{spec.name}")),
    }
    if spec.description is not None:
        request["description"] = spec.description
    if spec.encryption_key_arn is not None:
        request["encryptionKeyArn"] = spec.encryption_key_arn
    if spec.execution_role_arn is not None:
        request["memoryExecutionRoleArn"] = spec.execution_role_arn
    if spec.strategies:
        request["memoryStrategies"] = [serialize_strategy(strategy) for strategy in spec.strategies]
    if spec.indexed_keys:
        request["indexedKeys"] = [
            {"key": entry.key, "type": entry.value_type.value} for entry in spec.indexed_keys
        ]
    if spec.namespace_keys:
        keys: list[dict[str, Any]] = []
        for entry in spec.namespace_keys:
            item: dict[str, Any] = {"key": entry.key}
            validation: dict[str, Any] = {}
            if entry.allowed_values:
                validation["allowedValues"] = list(entry.allowed_values)
            if entry.regex_pattern:
                validation["regexPattern"] = entry.regex_pattern
            if validation:
                item["validation"] = validation
            keys.append(item)
        request["namespaceKeys"] = keys
    if spec.stream_delivery is not None:
        request["streamDeliveryResources"] = {
            "resources": [
                {
                    "kinesis": {
                        "dataStreamArn": spec.stream_delivery.data_stream_arn,
                        "contentConfigurations": [
                            {
                                "type": "MEMORY_RECORDS",
                                "level": spec.stream_delivery.content_level.value,
                            }
                        ],
                    }
                }
            ]
        }
    if spec.tags:
        request["tags"] = dict(spec.tags)
    return request
