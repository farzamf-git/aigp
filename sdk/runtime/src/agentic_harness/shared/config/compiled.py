"""Source-bound compiled configuration consumption without Console dependencies.

The expected bundle digest and subject come from a separately approved
execution binding. A digest copied from the downloaded bundle is not approval.
Application Settings and runtime binding/admission validation are mandatory
injected consumers; this loader never imports or executes application code.
"""

from __future__ import annotations

import copy
import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Literal

from pydantic import Field, StrictInt, field_validator, model_validator

from agentic_harness.shared.config.canonical import CANONICALIZATION_VERSION, parse_finite_json
from agentic_harness.shared.contracts import ImmutableSchema

MAX_ARTIFACT_BYTES = 4 * 1024 * 1024
MAX_BUNDLE_BYTES = 16 * 1024 * 1024


class CompiledBindingSubject(ImmutableSchema):
    application_ref: str = Field(pattern=r"^application:[A-Za-z0-9_.:-]+$", max_length=512)
    environment: str = Field(pattern=r"^environment:[A-Za-z0-9_.:-]+$", max_length=512)
    scope_ref: str = Field(min_length=1, max_length=512)
    target_binding_ref: str = Field(min_length=1, max_length=512)
    source_subject_ref: str = Field(min_length=1, max_length=512)
    sdk_release_ref: str = Field(min_length=1, max_length=512)
    adopter_ref: str = Field(min_length=1, max_length=512)
    compiler_revision: str = Field(min_length=1, max_length=128)
    compilation_ref: str = Field(min_length=1, max_length=512)


class CompiledBundleExpectation(ImmutableSchema):
    """Trusted, out-of-band approved binding coordinates, never bundle-derived."""

    bundle_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    subject: CompiledBindingSubject
    generator_version: str = Field(min_length=1, max_length=128)
    wiring_template_ref: str = Field(min_length=1, max_length=512)


class CompiledArtifactDescriptor(ImmutableSchema):
    filename: str = Field(min_length=1, max_length=256)
    size_bytes: StrictInt = Field(ge=0, le=MAX_ARTIFACT_BYTES)
    digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")

    @field_validator("filename")
    @classmethod
    def relative_filename(cls, value):
        path = PurePosixPath(value)
        if path.is_absolute() or "\\" in value or "\0" in value or any(
            part in {"", ".", ".."} for part in value.split("/")
        ) or str(path) != value:
            raise ValueError("Compiled artifact filename must be a safe relative path")
        return value


class CompiledBundleManifest(ImmutableSchema):
    schema_version: Literal["aigp.generated-bundle.v1"]
    canonicalization_revision: Literal["aigp-json-v1"]
    generator_version: str
    subject: CompiledBindingSubject
    wiring_template_ref: str
    files: tuple[CompiledArtifactDescriptor, ...] = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def unique_files(self):
        names = [item.filename for item in self.files]
        if len(set(names)) != len(names) or "bundle.manifest.json" in names:
            raise ValueError("Compiled manifest has duplicate or recursive file entries")
        if sum(item.size_bytes for item in self.files) > MAX_BUNDLE_BYTES:
            raise ValueError("Compiled bundle exceeds its approved total byte limit")
        return self


class EffectiveConfiguration(CompiledBindingSubject):
    schema_version: Literal["aigp.compiled-configuration.v1"]
    settings: dict
    runtime_binding_plan: dict
    secret_policies: tuple[dict, ...]


@dataclass(frozen=True)
class ValidatedCompiledConfiguration[SettingsT]:
    subject: CompiledBindingSubject
    settings: SettingsT
    runtime_binding_plan: Mapping
    secret_policies: tuple[Mapping, ...]
    bundle_digest: str
    artifact_digests: Mapping[str, str]


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(child) for key, child in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(child) for child in value)
    return value


def _digest(content):
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _manifest(content, expected):
    if len(content) > MAX_ARTIFACT_BYTES or _digest(content) != expected.bundle_digest:
        raise ValueError("Compiled manifest differs from the approved artifact digest")
    manifest = CompiledBundleManifest.model_validate(parse_finite_json(content, maximum_bytes=MAX_ARTIFACT_BYTES))
    if (
        manifest.subject != expected.subject
        or manifest.generator_version != expected.generator_version
        or manifest.wiring_template_ref != expected.wiring_template_ref
        or manifest.canonicalization_revision != CANONICALIZATION_VERSION
    ):
        raise ValueError("Compiled manifest differs from the approved binding subject")
    return manifest


def load_compiled_configuration[SettingsT](
    files: Mapping[str, bytes],
    *,
    expected: CompiledBundleExpectation,
    settings_validator: Callable[[dict], SettingsT],
    binding_validator: Callable[[CompiledBindingSubject, dict, tuple[dict, ...]], None],
) -> ValidatedCompiledConfiguration[SettingsT]:
    """Verify exact artifacts then invoke actual application/startup consumers.

    ``binding_validator`` checks the approved runtime binding/admission and
    secret-reference policy at startup. Validation errors propagate fail closed;
    no ambient YAML, environment fallback or unapproved override is applied.
    """
    if not callable(settings_validator) or not callable(binding_validator):
        raise ValueError("Application settings and startup binding validators are required")
    if len(files) > 257 or any(
        not isinstance(name, str) or not isinstance(data, bytes) or len(data) > MAX_ARTIFACT_BYTES
        for name, data in files.items()
    ) or sum(len(data) for data in files.values()) > MAX_BUNDLE_BYTES + MAX_ARTIFACT_BYTES:
        raise ValueError("Compiled bundle exceeds its approved type or byte limits")
    # Detach the input once so later caller mutations cannot alter verification.
    content = {name: bytes(data) for name, data in files.items()}
    if "bundle.manifest.json" not in content:
        raise ValueError("Compiled bundle manifest is required")
    manifest = _manifest(content["bundle.manifest.json"], expected)
    if set(content) != {item.filename for item in manifest.files} | {"bundle.manifest.json"}:
        raise ValueError("Compiled bundle contains missing or undeclared artifacts")
    for item in manifest.files:
        data = content[item.filename]
        if len(data) != item.size_bytes or _digest(data) != item.digest:
            raise ValueError("Compiled artifact differs from its approved size or digest")
    if "effective-configuration.json" not in content:
        raise ValueError("Compiled bundle has no application configuration")
    configuration = EffectiveConfiguration.model_validate(
        parse_finite_json(content["effective-configuration.json"], maximum_bytes=MAX_ARTIFACT_BYTES)
    )
    actual_subject = CompiledBindingSubject.model_validate({
        key: getattr(configuration, key) for key in CompiledBindingSubject.model_fields
    })
    if actual_subject != expected.subject:
        raise ValueError("Application configuration belongs to another approved execution binding")
    runtime_plan = copy.deepcopy(configuration.runtime_binding_plan)
    secret_policies = tuple(copy.deepcopy(item) for item in configuration.secret_policies)
    binding_validator(actual_subject, runtime_plan, secret_policies)
    settings = settings_validator(copy.deepcopy(configuration.settings))
    if settings is None:
        raise ValueError("Application settings validator did not return validated settings")
    return ValidatedCompiledConfiguration(
        subject=actual_subject, settings=settings,
        runtime_binding_plan=_freeze(configuration.runtime_binding_plan),
        secret_policies=tuple(_freeze(item) for item in configuration.secret_policies),
        bundle_digest=expected.bundle_digest,
        artifact_digests=MappingProxyType({item.filename: item.digest for item in manifest.files}),
    )


def load_compiled_configuration_directory[SettingsT](
    directory: str | Path,
    *,
    expected: CompiledBundleExpectation,
    settings_validator: Callable[[dict], SettingsT],
    binding_validator: Callable[[CompiledBindingSubject, dict, tuple[dict, ...]], None],
) -> ValidatedCompiledConfiguration[SettingsT]:
    """Read only approved contained files; reject symlink escape and oversized data."""
    root = Path(directory).resolve(strict=True)

    def read_file(filename):
        path = (root / filename).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size > MAX_ARTIFACT_BYTES:
            raise ValueError("Compiled artifact escapes its directory or size limit")
        with path.open("rb") as stream:
            result = stream.read(MAX_ARTIFACT_BYTES + 1)
        if len(result) > MAX_ARTIFACT_BYTES:
            raise ValueError("Compiled artifact exceeds its approved size")
        return result

    manifest_bytes = read_file("bundle.manifest.json")
    manifest = _manifest(manifest_bytes, expected)
    expected_files = {item.filename for item in manifest.files} | {"bundle.manifest.json"}
    expected_directories = {
        str(parent)
        for filename in expected_files
        for parent in PurePosixPath(filename).parents
        if str(parent) != "."
    }
    observed_files = set()
    pending_directories = [root]
    # Only declared parent directories can enter the scan, which bounds the
    # inventory by the already verified manifest rather than ambient disk size.
    while pending_directories:
        directory_path = pending_directories.pop()
        for path in directory_path.iterdir():
            filename = path.relative_to(root).as_posix()
            resolved = path.resolve(strict=True)
            if not resolved.is_relative_to(root):
                raise ValueError("Compiled artifact escapes its directory")
            if path.is_dir():
                if path.is_symlink() or filename not in expected_directories:
                    raise ValueError("Compiled bundle contains an undeclared or linked directory")
                pending_directories.append(path)
            elif path.is_file() and filename in expected_files:
                observed_files.add(filename)
            else:
                raise ValueError("Compiled bundle contains an undeclared or non-file artifact")
    if observed_files != expected_files:
        raise ValueError("Compiled bundle contains missing artifacts")
    files = {item.filename: read_file(item.filename) for item in manifest.files}
    files["bundle.manifest.json"] = manifest_bytes
    return load_compiled_configuration(
        files, expected=expected, settings_validator=settings_validator, binding_validator=binding_validator
    )
