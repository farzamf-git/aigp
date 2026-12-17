"""Installed runtime consumer validates artifacts and startup boundaries, without Console."""

import hashlib

import pytest
from pydantic import ValidationError

from agentic_harness.shared.config import (
    CompiledBindingSubject,
    CompiledBundleExpectation,
    ConfigModel,
    load_compiled_configuration,
    load_compiled_configuration_directory,
)
from agentic_harness.shared.config.canonical import canonical_bytes, parse_finite_json


def sha(content):
    return "sha256:" + hashlib.sha256(content).hexdigest()


class Settings(ConfigModel):
    budget: int


def bundle():
    subject = CompiledBindingSubject(
        application_ref="application:sample", environment="environment:test", scope_ref="scope:sample-test",
        target_binding_ref="target:sample", source_subject_ref="source:sample@commit", sdk_release_ref="sdk:current",
        adopter_ref="adopter:sample", compiler_revision="aigp-compiler-v1", compilation_ref="compilation:sample",
    )
    configuration = canonical_bytes({
        "schema_version": "aigp.compiled-configuration.v1", **subject.model_dump(), "settings": {"budget": 10},
        "runtime_binding_plan": {"binding_ref": "binding:approved"}, "secret_policies": [],
    })
    files = {"effective-configuration.json": configuration, "generated/boundary_bindings.py": b"# approved\n"}
    manifest = canonical_bytes({
        "schema_version": "aigp.generated-bundle.v1", "canonicalization_revision": "aigp-json-v1",
        "generator_version": "aigp-wiring-v1", "subject": subject, "wiring_template_ref": "template:approved",
        "files": [{"filename": name, "size_bytes": len(data), "digest": sha(data)} for name, data in files.items()],
    })
    files["bundle.manifest.json"] = manifest
    return files, CompiledBundleExpectation(
        bundle_digest=sha(manifest), subject=subject,
        generator_version="aigp-wiring-v1", wiring_template_ref="template:approved",
    )


def check_binding(subject, bindings, secrets):
    assert subject.application_ref == "application:sample"
    if bindings != {"binding_ref": "binding:approved"} or secrets:
        raise ValueError("Startup admission denied")


def load(files, expected, **kwargs):
    return load_compiled_configuration(files, expected=expected, settings_validator=Settings.model_validate,
                                       binding_validator=kwargs.get("binding_validator", check_binding))


def test_actual_application_settings_and_startup_consumer_are_invoked():
    files, expected = bundle()
    result = load(files, expected)
    assert isinstance(result.settings, Settings) and result.settings.budget == 10
    assert result.bundle_digest == expected.bundle_digest
    with pytest.raises(TypeError):
        result.runtime_binding_plan["binding_ref"] = "binding:tampered"


def test_digest_and_subject_are_independent_of_downloaded_bundle():
    files, expected = bundle()
    files["effective-configuration.json"] += b" "
    with pytest.raises(ValueError, match="size or digest"):
        load(files, expected)
    files, expected = bundle()
    wrong = expected.model_copy(update={"subject": expected.subject.model_copy(update={"environment": "environment:other"})})
    with pytest.raises(ValueError, match="binding subject"):
        load(files, wrong)
    files["extra.json"] = b"{}"
    with pytest.raises(ValueError, match="undeclared"):
        load(files, expected)


def test_consumers_fail_closed_and_no_fallback_is_loaded():
    files, expected = bundle()
    with pytest.raises(ValueError, match="validators are required"):
        load_compiled_configuration(files, expected=expected, settings_validator=None, binding_validator=check_binding)
    with pytest.raises(ValidationError):
        load_compiled_configuration(files, expected=expected,
                                    settings_validator=lambda values: Settings.model_validate({**values, "unreviewed": True}),
                                    binding_validator=check_binding)
    def deny(*_):
        raise ValueError("Current admission revoked")
    with pytest.raises(ValueError, match="admission revoked"):
        load(files, expected, binding_validator=deny)


def test_directory_consumer_rejects_symlink_escape(tmp_path):
    files, expected = bundle()
    root = tmp_path / "bundle"
    root.mkdir()
    for name, data in files.items():
        destination = root / name
        destination.parent.mkdir(exist_ok=True)
        destination.write_bytes(data)
    loaded = load_compiled_configuration_directory(root, expected=expected, settings_validator=Settings.model_validate,
                                                   binding_validator=check_binding)
    assert loaded.settings.budget == 10
    outside = tmp_path / "outside.json"
    outside.write_bytes(files["effective-configuration.json"])
    destination = root / "effective-configuration.json"
    destination.unlink()
    destination.symlink_to(outside)
    with pytest.raises(ValueError, match="escapes"):
        load_compiled_configuration_directory(root, expected=expected, settings_validator=Settings.model_validate,
                                               binding_validator=check_binding)


@pytest.mark.parametrize("extra", ["extra.json", "generated/unreviewed.py", "unreviewed"])
def test_directory_consumer_rejects_undeclared_artifacts_and_directories(tmp_path, extra):
    files, expected = bundle()
    for name, data in files.items():
        destination = tmp_path / name
        destination.parent.mkdir(exist_ok=True)
        destination.write_bytes(data)
    extra_path = tmp_path / extra
    if extra == "unreviewed":
        extra_path.mkdir()
    else:
        extra_path.write_bytes(b"unreviewed")
    with pytest.raises(ValueError, match="undeclared"):
        load_compiled_configuration_directory(tmp_path, expected=expected, settings_validator=Settings.model_validate,
                                               binding_validator=check_binding)


@pytest.mark.parametrize("value", [b'{"number":1e400}', b'{"number":-1e400}', b'{"bad":"\\ud800"}', b'{"\\udfff":1}', b'"\xff"'])
def test_finite_json_rejects_overflow_and_invalid_unicode(value):
    with pytest.raises(ValueError):
        parse_finite_json(value)
