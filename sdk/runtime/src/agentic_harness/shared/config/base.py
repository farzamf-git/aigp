"""Config base type + the shared AWS environment model.

``ConfigModel`` is the base every platform and application config section
inherits. It builds on the schema conventions in ``agentic_harness.shared.contracts`` (strict,
whitespace-stripped, validate-on-assignment) but is deliberately **mutable**:
config sections are constructed from YAML and then have a handful of values
overridden from the environment in place (see :mod:`agentic_harness.shared.config.env`), so
assignment must stay valid and validated.

``AwsEnvironment`` is the shared notion of "which AWS account/region/credentials
this process talks to." The platform packages thread a region (and, later, this
whole object) through their AWS calls; an application's richer AWS config
composes or derives from this rather than re-declaring the same fields.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class ConfigModel(BaseModel):
    """Base for configuration sections: strict, mutable, validate-on-assignment.

    Unlike ``agentic_harness.shared.contracts.ImmutableSchema`` (frozen value objects), config
    sections are built from YAML then selectively overridden from the environment,
    so this base keeps instances mutable while still validating every assignment
    and stripping string whitespace. Unknown keys fail closed so misspelled or
    stale deployment settings cannot silently weaken a workload.
    """

    model_config = ConfigDict(
        str_strip_whitespace=True,
        validate_assignment=True,
        extra="forbid",
    )


class AwsEnvironment(ConfigModel):
    """The AWS account/region/credentials a process is bound to.

    Non-sensitive routing (``region``, optional ``account_id``/``endpoint_url``)
    plus the resolved credential surface. ``credentials_available`` records
    whether usable credentials were found, so a caller can degrade gracefully
    (skip AWS calls in local dev/tests) instead of failing on first use.

    Sensitive fields are populated from the environment / credential chain by the
    application, never from YAML.
    """

    region: str = Field(default="us-east-1")
    account_id: str | None = Field(default=None)
    endpoint_url: str | None = Field(default=None)
    profile: str | None = Field(default=None)
    access_key_id: str | None = Field(default=None, exclude=True, repr=False)
    secret_access_key: str | None = Field(default=None, exclude=True, repr=False)
    session_token: str | None = Field(default=None, exclude=True, repr=False)
    credentials_available: bool = Field(default=False)


# Type alias for an AWS environment argument: either a bare region string or a
# full ``AwsEnvironment``. Platform packages that historically took ``region: str``
# accept this union so a caller can pass the richer object without a breaking
# change — the region is the same string either way.
AwsRegionOrEnvironment = "str | AwsEnvironment"


def as_region(value: str | AwsEnvironment) -> str:
    """Return the region string from a region string or an :class:`AwsEnvironment`.

    Lets a platform entry point accept ``str | AwsEnvironment`` uniformly and
    keep constructing region-scoped boto3 clients exactly as before when given a
    plain string.
    """
    if isinstance(value, AwsEnvironment):
        return value.region
    return value


def client_kwargs(value: str | AwsEnvironment) -> dict:
    """Return boto3 client kwargs derived from a region string or ``AwsEnvironment``.

    Always includes ``region_name``; when an :class:`AwsEnvironment` carries an
    ``endpoint_url``, it is included too. Intended for call sites that want to
    honor a custom endpoint (e.g. LocalStack / VPC endpoints) while still working
    unchanged for a bare region string.
    """
    if isinstance(value, AwsEnvironment):
        kwargs: dict = {"region_name": value.region}
        if value.endpoint_url:
            kwargs["endpoint_url"] = value.endpoint_url
        return kwargs
    return {"region_name": value}
