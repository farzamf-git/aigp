"""Versioned AWS observability investigation query definitions."""

from __future__ import annotations

import re
from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

from pydantic import Field, field_validator, model_validator

from agentic_harness.shared.contracts import ImmutableSchema

_PLACEHOLDER = re.compile(r"\{\{([a-z][a-z0-9_]*)\}\}")
_OPAQUE_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._~:/+=-]{0,511}$")
_AWS_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,255}$")
_RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")


class QueryBackend(StrEnum):
    """Supported query-language families."""

    CLOUDWATCH_LOGS_INSIGHTS = "cloudwatch_logs_insights"
    ATHENA = "athena"


class QueryParameterKind(StrEnum):
    """Validation and rendering rules for query template parameters."""

    OPAQUE_REFERENCE = "opaque_reference"
    AWS_IDENTIFIER = "aws_identifier"
    RFC3339_TIMESTAMP = "rfc3339_timestamp"


class QueryParameter(ImmutableSchema):
    """One typed placeholder accepted by a query definition."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    kind: QueryParameterKind
    description: str = Field(default="", max_length=512)

    def render(self, value: str) -> str:
        """Validate and quote one value for the target query template."""

        if self.kind is QueryParameterKind.AWS_IDENTIFIER:
            if _AWS_IDENTIFIER.fullmatch(value) is None:
                raise ValueError(f"{self.name} must be an AWS/Athena identifier")
            return value
        if self.kind is QueryParameterKind.RFC3339_TIMESTAMP:
            if _RFC3339.fullmatch(value) is None:
                raise ValueError(f"{self.name} must be an RFC3339 timestamp")
        elif _OPAQUE_REFERENCE.fullmatch(value) is None:
            raise ValueError(f"{self.name} must be a bounded opaque reference")
        return f"'{value}'"


class QueryDefinition(ImmutableSchema):
    """A versioned investigation query with typed placeholders."""

    query_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,127}$")
    version: int = Field(default=1, ge=1, le=10_000)
    title: str = Field(min_length=1, max_length=128)
    description: str = Field(min_length=1, max_length=1024)
    backend: QueryBackend
    query: str = Field(min_length=1, max_length=16_384)
    parameters: tuple[QueryParameter, ...] = ()
    required_fields: frozenset[str] = Field(default_factory=frozenset)
    log_group_roles: frozenset[str] = Field(default_factory=frozenset)

    @field_validator("required_fields", "log_group_roles")
    @classmethod
    def _normalize_names(cls, values: frozenset[str]) -> frozenset[str]:
        return frozenset(value.strip() for value in values if value.strip())

    @model_validator(mode="after")
    def _validate_placeholders(self) -> QueryDefinition:
        declared = [parameter.name for parameter in self.parameters]
        if len(declared) != len(set(declared)):
            raise ValueError("query parameter names must be unique")
        present = set(_PLACEHOLDER.findall(self.query))
        if present != set(declared):
            raise ValueError(
                "query placeholders and declared parameters must match exactly: "
                f"placeholders={sorted(present)}, parameters={sorted(declared)}"
            )
        return self

    @property
    def catalog_key(self) -> str:
        """Return the stable versioned catalog key."""

        return f"{self.query_id}@v{self.version}"

    def render(self, **values: str) -> str:
        """Render a query after validating every declared parameter."""

        expected = {parameter.name for parameter in self.parameters}
        supplied = set(values)
        if supplied != expected:
            missing = sorted(expected - supplied)
            unexpected = sorted(supplied - expected)
            raise ValueError(
                f"query parameters do not match; missing={missing}, unexpected={unexpected}"
            )
        rendered = self.query
        for parameter in self.parameters:
            rendered = rendered.replace(
                "{{" + parameter.name + "}}",
                parameter.render(values[parameter.name]),
            )
        return rendered


JOURNEY_TIMELINE = QueryDefinition(
    query_id="journey.timeline",
    title="Journey timeline",
    description="Reconstruct canonical events for one opaque journey in time order.",
    backend=QueryBackend.CLOUDWATCH_LOGS_INSIGHTS,
    query="""fields @timestamp, event, journey_phase, enforcement_point,
       principal_ref, agent_ref, workload_ref, target_type,
       decision_effect, decision_ref, trace_id, span_id, outcome
| filterIndex journey_id = {{journey_id}}
| filter journey_id = {{journey_id}}
| sort @timestamp asc""",
    parameters=(
        QueryParameter(
            name="journey_id",
            kind=QueryParameterKind.OPAQUE_REFERENCE,
            description="Opaque server-generated journey reference.",
        ),
    ),
    required_fields=frozenset({"journey_id", "event"}),
    log_group_roles=frozenset({"application", "security_events"}),
)

IDENTITY_CONTINUITY_GAPS = QueryDefinition(
    query_id="identity.continuity_gaps",
    title="Identity continuity gaps",
    description="Find authorization evidence missing principal, agent, workload, or authority refs.",
    backend=QueryBackend.CLOUDWATCH_LOGS_INSIGHTS,
    query="""fields @timestamp, event, enforcement_point, journey_id,
       principal_ref, agent_ref, workload_ref, authority_ref
| filter event = "authorization.evaluated"
| filter isblank(principal_ref)
      or isblank(agent_ref)
      or isblank(workload_ref)
      or isblank(authority_ref)
| stats count(*) as missing_evidence by enforcement_point""",
    required_fields=frozenset(
        {
            "event",
            "enforcement_point",
            "journey_id",
            "principal_ref",
            "agent_ref",
            "workload_ref",
            "authority_ref",
        }
    ),
    log_group_roles=frozenset({"security_events"}),
)

AUTHORIZATION_DECISIONS = QueryDefinition(
    query_id="authorization.decisions",
    title="Authorization deny/error investigation",
    description="Aggregate denied and failed authorization decisions by enforcement point.",
    backend=QueryBackend.CLOUDWATCH_LOGS_INSIGHTS,
    query="""fields @timestamp, journey_id, enforcement_point, action,
       target_type, decision_effect, decision_ref, policy_ref, policy_mode
| filter decision_effect in ["DENY", "ERROR"]
| stats count(*) as decisions by enforcement_point, policy_mode, target_type
| sort decisions desc""",
    required_fields=frozenset(
        {
            "journey_id",
            "enforcement_point",
            "decision_effect",
            "decision_ref",
        }
    ),
    log_group_roles=frozenset({"security_events"}),
)

CLOUDTRAIL_REQUEST_JOIN = QueryDefinition(
    query_id="cloudtrail.request_join",
    title="CloudTrail request join",
    description="Locate an AWS API event by request ID and bounded time window.",
    backend=QueryBackend.ATHENA,
    query="""SELECT eventtime, eventsource, eventname, awsregion, sourceipaddress,
       useridentity, requestid, resources, errorcode, errormessage
FROM {{cloudtrail_table}}
WHERE from_iso8601_timestamp(eventtime)
      BETWEEN from_iso8601_timestamp({{start_time}})
          AND from_iso8601_timestamp({{end_time}})
  AND requestid = {{aws_request_id}}
ORDER BY eventtime ASC""",
    parameters=(
        QueryParameter(
            name="cloudtrail_table",
            kind=QueryParameterKind.AWS_IDENTIFIER,
            description="Glue/Athena CloudTrail table, optionally database-qualified.",
        ),
        QueryParameter(
            name="start_time",
            kind=QueryParameterKind.RFC3339_TIMESTAMP,
            description="Inclusive UTC/RFC3339 investigation-window start.",
        ),
        QueryParameter(
            name="end_time",
            kind=QueryParameterKind.RFC3339_TIMESTAMP,
            description="Inclusive UTC/RFC3339 investigation-window end.",
        ),
        QueryParameter(
            name="aws_request_id",
            kind=QueryParameterKind.OPAQUE_REFERENCE,
            description="AWS request ID recorded in application evidence.",
        ),
    ),
    required_fields=frozenset({"aws_request_id", "journey_id"}),
    log_group_roles=frozenset({"cloudtrail_archive", "application", "security_events"}),
)

QUERY_CATALOG: Mapping[str, QueryDefinition] = MappingProxyType(
    {
        definition.query_id: definition
        for definition in (
            JOURNEY_TIMELINE,
            IDENTITY_CONTINUITY_GAPS,
            AUTHORIZATION_DECISIONS,
            CLOUDTRAIL_REQUEST_JOIN,
        )
    }
)


def query_definition(query_id: str) -> QueryDefinition:
    """Return a catalog definition or raise a stable lookup error."""

    try:
        return QUERY_CATALOG[query_id]
    except KeyError as exc:
        raise ValueError(f"unknown observability query {query_id!r}") from exc
