"""Load deployment-approved grants from an immutable private hosting artifact.

This Console adapter has no caller-controlled source or mutable object fallback.
The legacy environment mappings remain supported when no compact reference is
configured. An incomplete or invalid compact configuration always fails closed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from types import MappingProxyType

MAX_BYTES = 262_144
SCHEMA_VERSION = "aigp.console.authorization.v1"
ENV_PREFIX = "AIGP_CONSOLE_AUTHORIZATION_"
FIELDS = ("BUCKET", "KEY", "VERSION", "SHA256")


def invalid(reason: str) -> RuntimeError:
    # Never include artifact content, native exceptions, or rejected grant data.
    return RuntimeError(f"Deployed authorization configuration is invalid ({reason}).")


@dataclass(frozen=True)
class AuthorizationReference:
    bucket: str
    key: str
    version: str
    sha256: str
    region: str | None


@dataclass(frozen=True)
class AuthorizationConfiguration:
    role_actions: Mapping[str, tuple[str, ...]]
    group_scopes: Mapping[str, tuple[str, ...]]

    def mapping(self, name: str) -> dict[str, list[str]]:
        value = self.role_actions if name == "AIGP_CONSOLE_ROLE_ACTIONS" else self.group_scopes
        # Callers cannot alter the cached grants through a mutable projection.
        return {key: list(items) for key, items in value.items()}


def configured_reference(environ: Mapping[str, str] | None = None) -> AuthorizationReference | None:
    environ = os.environ if environ is None else environ
    values = [environ.get(ENV_PREFIX + name) for name in FIELDS]
    if not any(value not in (None, "") for value in values):
        return None
    if not all(isinstance(value, str) and value for value in values):
        raise invalid("incomplete_reference")
    bucket, key, version, digest = values
    trusted_bucket = environ.get("AIGP_CONSOLE_MANIFEST_BUCKET")
    if not trusted_bucket or bucket != trusted_bucket:
        raise invalid("bucket_mismatch")
    if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise invalid("digest_reference")
    if key != f"authorization-config/{digest}.json":
        raise invalid("key_mismatch")
    if version == "null" or len(version) > 1024 or any(ord(char) <= 32 or ord(char) == 127 for char in version):
        raise invalid("version_reference")
    return AuthorizationReference(bucket, key, version, digest, environ.get("AWS_REGION"))


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise invalid("duplicate_key")
        value[key] = item
    return value


def _mapping(value, *, scopes: bool) -> Mapping[str, tuple[str, ...]]:
    if not isinstance(value, dict) or len(value) > 4096:
        raise invalid("mapping_shape")
    output = {}
    for role, entries in value.items():
        if (not isinstance(role, str) or not role or role != role.strip() or len(role) > 256
                or any(ord(char) < 32 or ord(char) == 127 for char in role)
                or not isinstance(entries, list) or len(entries) > 4096):
            raise invalid("mapping_entry")
        for entry in entries:
            if not isinstance(entry, str) or not entry or len(entry) > 512 or entry != entry.strip():
                raise invalid("mapping_value")
            if scopes:
                if "*" in entry or ":" not in entry or any(ord(char) <= 32 or ord(char) == 127 for char in entry):
                    raise invalid("explicit_scope_required")
            elif re.fullmatch(r"(?:[a-z][a-z0-9_:-]*|\*)", entry) is None:
                raise invalid("action_reference")
        if len(set(entries)) != len(entries):
            raise invalid("duplicate_grant")
        output[role] = tuple(entries)
    return MappingProxyType(output)


def _configuration(value) -> AuthorizationConfiguration:
    if (not isinstance(value, dict) or set(value) != {"schema_version", "role_actions", "group_scopes"}
            or value["schema_version"] != SCHEMA_VERSION):
        raise invalid("artifact_schema")
    return AuthorizationConfiguration(
        role_actions=_mapping(value["role_actions"], scopes=False),
        group_scopes=_mapping(value["group_scopes"], scopes=True),
    )


def validate_authorization_config(payload) -> dict:
    """Pure shared producer/consumer validator; return detached closed mappings."""
    configuration = _configuration(payload)
    return {
        "schema_version": SCHEMA_VERSION,
        "role_actions": configuration.mapping("AIGP_CONSOLE_ROLE_ACTIONS"),
        "group_scopes": configuration.mapping("AIGP_CONSOLE_GROUP_SCOPES"),
    }


def _read(reference: AuthorizationReference, client) -> AuthorizationConfiguration:
    try:
        response = client.get_object(Bucket=reference.bucket, Key=reference.key, VersionId=reference.version)
    except Exception:
        raise invalid("artifact_unavailable") from None
    body = response.get("Body")
    try:
        size = response.get("ContentLength")
        if response.get("VersionId") != reference.version:
            raise invalid("version_mismatch")
        if type(size) is not int or not 0 < size <= MAX_BYTES:
            raise invalid("artifact_size")
        if body is None or not callable(getattr(body, "read", None)):
            raise invalid("artifact_body")
        raw = body.read(MAX_BYTES + 1)
        if not isinstance(raw, bytes) or len(raw) != size or len(raw) > MAX_BYTES:
            raise invalid("artifact_size")
    except RuntimeError:
        raise
    except Exception:
        raise invalid("artifact_unavailable") from None
    finally:
        if body is not None and callable(getattr(body, "close", None)):
            try:
                body.close()
            except Exception:
                pass
    if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), reference.sha256):
        raise invalid("digest_mismatch")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=lambda _: (_ for _ in ()).throw(invalid("nonfinite_json")))
    except RuntimeError:
        raise
    except (ValueError, UnicodeError, RecursionError):
        raise invalid("artifact_json") from None
    return _configuration(value)


def load_authorization_artifact(client, bucket, key, version, digest, *, trusted_bucket: str) -> dict:
    """Read an exact prior host artifact using an independently trusted bucket."""
    reference = configured_reference({
        "AIGP_CONSOLE_MANIFEST_BUCKET": trusted_bucket,
        ENV_PREFIX + "BUCKET": bucket,
        ENV_PREFIX + "KEY": key,
        ENV_PREFIX + "VERSION": version,
        ENV_PREFIX + "SHA256": digest,
    })
    configuration = _read(reference, client)
    return {
        "schema_version": SCHEMA_VERSION,
        "role_actions": configuration.mapping("AIGP_CONSOLE_ROLE_ACTIONS"),
        "group_scopes": configuration.mapping("AIGP_CONSOLE_GROUP_SCOPES"),
    }


@lru_cache(maxsize=4)
def _verified(reference: AuthorizationReference) -> AuthorizationConfiguration:
    import boto3

    return _read(reference, boto3.client("s3", region_name=reference.region))


def load_authorization_configuration(*, environ=None, client=None) -> AuthorizationConfiguration | None:
    reference = configured_reference(environ)
    if reference is None:
        return None
    return _read(reference, client) if client is not None else _verified(reference)


def authorization_mapping(name: str) -> dict[str, list[str]] | None:
    if name not in {"AIGP_CONSOLE_ROLE_ACTIONS", "AIGP_CONSOLE_GROUP_SCOPES"}:
        return None
    configuration = load_authorization_configuration()
    return configuration.mapping(name) if configuration is not None else None


def validate_configured_authorization() -> None:
    """Warm and validate the pinned artifact before any service/principal exists."""
    load_authorization_configuration()
