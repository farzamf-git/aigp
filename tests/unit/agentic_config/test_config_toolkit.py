"""agentic_harness.shared.config: the shared config foundation (base + loading toolkit)."""

from __future__ import annotations

import pytest
from pydantic import model_validator

from agentic_harness.shared.config import (
    RUNTIME_REFERENCE_BUNDLE_ENV,
    AwsEnvironment,
    ConfigModel,
    apply_env_overrides,
    apply_reference_overlay,
    apply_runtime_reference_bundle,
    as_region,
    build_section,
    cached_loader,
    client_kwargs,
    decode_runtime_reference_bundle,
    encode_runtime_reference_bundle,
    env_bool,
    infrastructure_references_path,
    load_infrastructure_references,
    load_reference_overlay,
    load_yaml,
    persist_infrastructure_references,
    resolve_secret,
    resolve_under,
)
from agentic_harness_testing.aws_shapes import shaped


class _Section(ConfigModel):
    host: str = "0.0.0.0"
    port: int = 8080
    enabled: bool = False


class _CoupledSection(ConfigModel):
    bucket: str | None = None
    key: str | None = None
    signing_key: str | None = None

    @model_validator(mode="after")
    def complete_tuple(self):
        values = (self.bucket, self.key, self.signing_key)
        if any(values) and not all(values):
            raise ValueError("deployment tuple must be complete")
        return self


class TestConfigModel:
    def test_defaults_and_mutable_validated_assignment(self):
        s = _Section()
        assert (s.host, s.port, s.enabled) == ("0.0.0.0", 8080, False)
        # Mutable + validate-on-assignment: coerces a str to int.
        s.port = "9090"
        assert s.port == 9090

    def test_extra_keys_fail_closed(self):
        with pytest.raises(ValueError, match="Extra inputs are not permitted"):
            build_section(_Section, {"host": "h", "unknown": "x"})


class TestAwsEnvironment:
    def test_defaults(self):
        env = AwsEnvironment()
        assert env.region == "us-east-1"
        assert env.credentials_available is False
        assert env.profile is None

    def test_as_region_accepts_str_or_environment(self):
        assert as_region("us-west-2") == "us-west-2"
        assert as_region(AwsEnvironment(region="eu-west-1")) == "eu-west-1"

    def test_client_kwargs_threads_endpoint(self):
        assert client_kwargs("us-east-1") == {"region_name": "us-east-1"}
        env = AwsEnvironment(region="eu-west-1", endpoint_url="https://localstack:4566")
        assert client_kwargs(env) == {
            "region_name": "eu-west-1",
            "endpoint_url": "https://localstack:4566",
        }

    def test_runtime_credentials_are_not_serialized_or_represented(self):
        env = AwsEnvironment(
            access_key_id="AKIAEXAMPLE",
            secret_access_key="secret",
            session_token="token",
            credentials_available=True,
        )

        assert "AKIAEXAMPLE" not in repr(env)
        assert "secret" not in repr(env)
        assert "access_key_id" not in env.model_dump()
        assert "secret_access_key" not in env.model_dump()
        assert "session_token" not in env.model_dump()


class TestServicePackagesAcceptAwsEnvironment:
    """Scope B: the service packages accept an AwsEnvironment where a region string was."""

    def test_inference_get_client_dual_accept(self, monkeypatch):
        from agentic_harness.shared.aws import clients

        sentinel = object()
        monkeypatch.setattr("boto3.client", lambda *args, **kwargs: sentinel)
        clients._cached_client.cache_clear()

        # Same (service, region) resolves to the same cached client whether passed
        # a string or an AwsEnvironment.
        a = clients.client("s3", "us-east-1")
        b = clients.client("s3", AwsEnvironment(region="us-east-1"))
        assert a is b
        clients._cached_client.cache_clear()

    def test_deployment_cloudformation_deployer_dual_accept(self):
        from agentic_harness_delivery.deployment import CloudFormationDeployer

        env = AwsEnvironment(region="eu-west-1", endpoint_url="https://localstack:4566")
        d = CloudFormationDeployer(env)
        assert d._region == "eu-west-1"
        assert d._client_kwargs == {
            "region_name": "eu-west-1",
            "endpoint_url": "https://localstack:4566",
        }

    def test_guardrails_apply_guardrail_normalizes_region(self):
        from agentic_harness.governance.guardrails.bedrock_api import apply_guardrail

        seen: dict = {}

        @shaped("bedrock-runtime")
        class _Client:
            def apply_guardrail(self, **kw):
                return {"action": "NONE"}

        def _factory(region):
            seen["region"] = region
            return _Client()

        apply_guardrail(
            "gid",
            "1",
            region=AwsEnvironment(region="ap-south-1"),
            content="x",
            client_factory=_factory,
        )
        assert seen["region"] == "ap-south-1"


class TestLoaderAndPaths:
    def test_load_yaml_missing_returns_empty(self, tmp_path):
        assert load_yaml(tmp_path / "nope.yaml") == {}

    def test_load_yaml_reads_mapping(self, tmp_path):
        p = tmp_path / "c.yaml"
        p.write_text("server:\n  port: 1234\n")
        assert load_yaml(p) == {"server": {"port": 1234}}

    def test_required_yaml_fails_closed(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_yaml(tmp_path / "required.yaml", required=True)

        invalid = tmp_path / "invalid.yaml"
        invalid.write_text("- not\n- an\n- object\n", encoding="utf-8")
        with pytest.raises(ValueError, match="must contain a YAML object"):
            load_yaml(invalid, required=True)

    def test_resolve_under_relative_and_absolute(self, tmp_path):
        assert resolve_under(tmp_path, "a/b.json") == str(tmp_path / "a/b.json")
        assert resolve_under(tmp_path, "/abs/x.json") == "/abs/x.json"


class TestEnvOverrides:
    def test_env_bool_parsing(self, monkeypatch):
        monkeypatch.setenv("FLAG", "yes")
        assert env_bool("FLAG") is True
        monkeypatch.setenv("FLAG", "off")
        assert env_bool("FLAG") is False
        monkeypatch.delenv("FLAG", raising=False)
        assert env_bool("FLAG") is None

    def test_apply_env_overrides_string_and_bool(self, monkeypatch):
        s = _Section()
        monkeypatch.setenv("HOST", "example.com")
        monkeypatch.setenv("ENABLED", "true")
        apply_env_overrides(s, {"HOST": "host", "ENABLED": ("enabled", env_bool), "PORT": "port"})
        assert s.host == "example.com"
        assert s.enabled is True
        # PORT unset -> untouched.
        assert s.port == 8080

    def test_apply_env_overrides_validates_interdependent_fields_atomically(self, monkeypatch):
        section = _CoupledSection()
        monkeypatch.setenv("BUCKET", "rates")
        monkeypatch.setenv("KEY", "rate-cards/current.json")
        monkeypatch.setenv("SIGNING_KEY", "arn:aws:kms:us-west-2:123456789012:key/rates")

        apply_env_overrides(
            section,
            {
                "BUCKET": "bucket",
                "KEY": "key",
                "SIGNING_KEY": "signing_key",
            },
        )

        assert section.bucket == "rates"
        assert section.key == "rate-cards/current.json"
        assert section.signing_key.endswith("/rates")

    def test_apply_env_overrides_leaves_model_unchanged_when_batch_is_invalid(self, monkeypatch):
        section = _CoupledSection()
        monkeypatch.setenv("BUCKET", "rates")

        with pytest.raises(ValueError, match="deployment tuple must be complete"):
            apply_env_overrides(
                section,
                {
                    "BUCKET": "bucket",
                    "KEY": "key",
                    "SIGNING_KEY": "signing_key",
                },
            )

        assert section == _CoupledSection()


class TestSecrets:
    def test_prefers_secrets_manager(self):
        @shaped("secretsmanager")
        class _Client:
            def get_secret_value(self, SecretId):  # noqa: N803 - boto3 kw name
                return {"SecretString": "from-sm"}

        val = resolve_secret(
            "some/secret", "us-east-1", env_var="X", client_factory=lambda r: _Client()
        )
        assert val == "from-sm"

    def test_falls_back_to_env_on_error(self, monkeypatch):
        @shaped("secretsmanager")
        class _Client:
            def get_secret_value(self, SecretId):  # noqa: N803
                raise RuntimeError("boom")

        monkeypatch.setenv("X", "from-env")
        val = resolve_secret(
            "some/secret", "us-east-1", env_var="X", client_factory=lambda r: _Client()
        )
        assert val == "from-env"

    def test_no_secret_id_uses_env(self, monkeypatch):
        monkeypatch.setenv("X", "env-only")
        assert resolve_secret(None, "us-east-1", env_var="X") == "env-only"


class TestCachedLoader:
    def test_memoizes_until_cleared(self):
        calls = {"n": 0}

        def _load():
            calls["n"] += 1
            return calls["n"]

        getter, clear = cached_loader(_load)
        assert getter() == 1
        assert getter() == 1  # cached
        clear()
        assert getter() == 2  # reloaded


class TestInfrastructureReferences:
    def test_runtime_bundle_round_trip_is_bounded_and_content_bound(self):
        references = {
            f"AGENTIC_REFERENCE_{index}": (
                f"arn:aws:service:us-west-2:123456789012:resource/{index}"
            )
            for index in range(70)
        }

        encoded = encode_runtime_reference_bundle(references)

        assert len(encoded) <= 5_000
        assert decode_runtime_reference_bundle(encoded) == references
        target = {}
        assert apply_runtime_reference_bundle(encoded, environ=target) == references
        assert target == references

        tampered = ("A" if encoded[0] != "A" else "B") + encoded[1:]
        with pytest.raises(ValueError, match="malformed|digest"):
            decode_runtime_reference_bundle(tampered)

    def test_runtime_bundle_rejects_conflicting_existing_reference(self):
        encoded = encode_runtime_reference_bundle({"AGENTIC_RUNTIME_REGISTRY_ID": "current"})

        with pytest.raises(ValueError, match="conflicts"):
            apply_runtime_reference_bundle(
                encoded,
                environ={"AGENTIC_RUNTIME_REGISTRY_ID": "stale"},
            )

        assert RUNTIME_REFERENCE_BUNDLE_ENV not in decode_runtime_reference_bundle(encoded)

    def test_runtime_bundle_rejects_excessive_expansion(self):
        with pytest.raises(ValueError, match="expands beyond"):
            encode_runtime_reference_bundle(
                {f"AGENTIC_REFERENCE_{index}": "x" * 16_000 for index in range(5)}
            )

    def test_source_replacement_removes_stale_owned_keys(self, tmp_path):
        path = infrastructure_references_path(tmp_path)
        persist_infrastructure_references(
            path,
            source="gateway",
            references={
                "AGENTIC_GATEWAY_ARN": (
                    "arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/old"
                ),
                "AGENTIC_GATEWAY_POLICY_ENGINE_ARN": (
                    "arn:aws:bedrock-agentcore:us-west-2:123456789012:policy-engine/old"
                ),
            },
            run_id="run-1",
            profile="certify-all",
            region="us-west-2",
        )
        persist_infrastructure_references(
            path,
            source="gateway",
            references={
                "AGENTIC_GATEWAY_ARN": (
                    "arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/new"
                ),
            },
            run_id="run-1",
            profile="certify-all",
            region="us-west-2",
        )

        manifest = load_infrastructure_references(
            path,
            expected_run_id="run-1",
            expected_region="us-west-2",
        )

        assert manifest.references == {
            "AGENTIC_GATEWAY_ARN": ("arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/new"),
        }
        assert manifest.metadata.account_id == "123456789012"

    def test_new_owner_removes_key_from_old_owner(self, tmp_path):
        path = infrastructure_references_path(tmp_path)
        common = {
            "run_id": "run-1",
            "profile": "certify-all",
            "region": "us-west-2",
        }
        persist_infrastructure_references(
            path,
            source="legacy-import",
            references={"AGENTIC_RUNTIME_REGISTRY_ID": "old"},
            **common,
        )
        persist_infrastructure_references(
            path,
            source="registry",
            references={"AGENTIC_RUNTIME_REGISTRY_ID": "current"},
            **common,
        )

        manifest = load_infrastructure_references(path)

        assert manifest.sources == {"registry": {"AGENTIC_RUNTIME_REGISTRY_ID": "current"}}

    def test_tampered_projection_is_rejected(self, tmp_path):
        path = infrastructure_references_path(tmp_path)
        persist_infrastructure_references(
            path,
            source="registry",
            references={"AGENTIC_RUNTIME_REGISTRY_ID": "registry-1"},
            run_id="run-1",
            profile="certify-all",
            region="us-west-2",
        )
        path.write_text(
            path.read_text(encoding="utf-8").replace("registry-1", "registry-stale", 1),
            encoding="utf-8",
        )

        with pytest.raises(ValueError, match="flattened|digest"):
            load_infrastructure_references(path)

    def test_sensitive_values_are_rejected(self, tmp_path):
        with pytest.raises(ValueError, match="sensitive"):
            persist_infrastructure_references(
                infrastructure_references_path(tmp_path),
                source="bad",
                references={"AWS_SESSION_TOKEN": "never-persist"},
                run_id="run-1",
                profile="certify-all",
                region="us-west-2",
            )

    def test_overlay_applies_canonical_yaml_and_reads_legacy_json(self, tmp_path):
        legacy = tmp_path / "runtime-environment.json"
        legacy.write_text('{"AGENTIC_RUNTIME_REGISTRY_ID":"legacy"}\n', encoding="utf-8")
        assert load_reference_overlay(tmp_path) == {"AGENTIC_RUNTIME_REGISTRY_ID": "legacy"}

        path = infrastructure_references_path(tmp_path)
        persist_infrastructure_references(
            path,
            source="existing-deployment",
            references={"AGENTIC_RUNTIME_REGISTRY_ID": "canonical"},
            run_id="run-1",
            profile="verify-existing",
            region="us-west-2",
            replace_all=True,
        )
        target = {}
        applied = apply_reference_overlay(
            tmp_path,
            environ=target,
            expected_run_id="run-1",
            expected_region="us-west-2",
        )

        assert applied == {"AGENTIC_RUNTIME_REGISTRY_ID": "canonical"}
        assert target == applied
