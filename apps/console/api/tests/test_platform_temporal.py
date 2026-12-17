"""Approved connection startup must not become a caller-selected provider."""
import hashlib
import io
import json

import pytest
from pydantic import ValidationError

from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api.providers.aws import platform_temporal as target
from aigp_console_api.temporal_services import MemoryTemporalInventory, TemporalOperationsService


def document():
    credential = {
        "secret_arn": "arn:aws:secretsmanager:us-west-2:123456789012:secret:approved-temporal-AbCdEf",
        "version_id": "a" * 32,
    }
    coordinates = {
        "platform_application_ref": "application:approved",
        "environment": "environment:validation",
    }
    return {
        "schema_version": "aigp.temporal.platform-configuration.v1",
        "profiles": [{
            "connection_profile_ref": "connection:approved",
            "namespace_name": "approved-namespace",
            "address": "temporal.example.test:7233",
            "server_name": "temporal.example.test",
            "region": "us-west-2",
            "server_ca": credential, "client_certificate": credential,
            "client_private_key": credential,
            "allowed_workflow_types": ["ApprovedWorkflow"],
            "approval_ref": "approval:platform",
            "verification_ref": "verification:connection",
        }],
        "services": [{
            **coordinates, "service_binding_ref": "service:approved",
            "owner_ref": "owner:platform", "ownership": "shared",
            "provider_profile_ref": "provider:temporal",
            "connection_profile_ref": "connection:approved",
            "revision": 1, "effective_snapshot_ref": "snapshot:approved",
            "effective_snapshot_digest": "sha256:" + "b" * 64,
            "namespace_binding_refs": ["namespace:approved"],
            "capability_observation_ref": "capabilities:approved",
        }],
        "namespaces": [{
            **coordinates, "namespace_binding_ref": "namespace:approved",
            "service_binding_ref": "service:approved",
            "namespace_name": "approved-namespace",
            "authorization_profile_ref": "authorization:approved",
            "starter_identity_ref": "identity:starter",
            "worker_identity_refs": ["identity:worker"],
            "queue_binding_refs": ["queue:approved"],
            "retention_policy_ref": "retention:approved",
            "codec_policy_ref": "codec:approved",
            "aggregate_scope": "ownership_ledger", "revision": 1,
        }],
        "queues": [{
            **coordinates, "queue_binding_ref": "queue:approved",
            "namespace_binding_ref": "namespace:approved",
            "service_binding_ref": "service:approved",
            "queue_name": "approved-queue", "task_types": ["workflow", "activity"],
            "workflow_types": ["ApprovedWorkflow"], "aggregate_scope": "shared",
        }],
    }


@shaped("s3")
class ObjectClient:
    def __init__(self, raw, version="version-approved"):
        self.raw, self.version, self.calls, self.stream = raw, version, [], None

    def get_object(self, **args):
        self.calls.append(args)
        self.stream = io.BytesIO(self.raw)
        return {"Body": self.stream, "ContentLength": len(self.raw), "VersionId": self.version}


def environment(raw):
    digest = hashlib.sha256(raw).hexdigest()
    return {
        "AIGP_CONSOLE_MANIFEST_BUCKET": "approved-private-bucket",
        target.PREFIX + "BUCKET": "approved-private-bucket",
        target.PREFIX + "KEY": f"approved-platform/temporal/{digest}.json",
        target.PREFIX + "VERSION": "version-approved",
        target.PREFIX + "SHA256": digest,
    }


def test_pinned_configuration_reads_exact_private_version_and_closes_stream():
    raw = json.dumps(document()).encode()
    client = ObjectClient(raw)
    result = target.load_configuration(environ=environment(raw), client=client)
    assert result.services[0].service_binding_ref == "service:approved"
    assert client.calls == [{
        "Bucket": "approved-private-bucket",
        "Key": environment(raw)[target.PREFIX + "KEY"], "VersionId": "version-approved",
    }]
    assert client.stream.closed


def test_compact_reference_preserves_exact_bytes_and_rejects_ambiguous_fallback():
    raw = json.dumps(document()).encode()
    env = environment(raw)
    fields = [env.pop(target.PREFIX + name) for name in ("BUCKET", "KEY", "VERSION", "SHA256")]
    env[target.PREFIX.rstrip("_")] = "\n".join(fields)
    client = ObjectClient(raw)
    assert target.load_configuration(environ=env, client=client).profiles
    env[target.PREFIX + "VERSION"] = "other"
    with pytest.raises(RuntimeError, match="ambiguous_reference"):
        target.load_configuration(environ=env, client=client)
    assert len(client.calls) == 1


@pytest.mark.parametrize("fault", ["partial", "foreign-bucket", "mutable-version", "altered-bytes", "wrong-version"])
def test_invalid_references_never_fall_back_or_connect(fault):
    raw = json.dumps(document()).encode()
    env, client = environment(raw), ObjectClient(raw)
    if fault == "partial":
        del env[target.PREFIX + "SHA256"]
    elif fault == "foreign-bucket":
        env[target.PREFIX + "BUCKET"] = "browser-selected-bucket"
    elif fault == "mutable-version":
        env[target.PREFIX + "VERSION"] = "null"
    elif fault == "altered-bytes":
        client.raw = raw + b" "
    else:
        client.version = "changed-version"
    with pytest.raises(RuntimeError, match="Approved Temporal configuration is invalid"):
        target.load_configuration(environ=env, client=client)
    if fault in {"partial", "foreign-bucket", "mutable-version"}:
        assert not client.calls
    else:
        assert client.stream.closed


@pytest.mark.parametrize("fault", ["cross-scope", "duplicate-profile", "unapproved-workflow", "unreferenced-queue"])
def test_binding_graph_prevents_cross_application_or_unapproved_joins(fault):
    value = document()
    if fault == "cross-scope":
        value["queues"][0]["platform_application_ref"] = "application:other"
    elif fault == "duplicate-profile":
        value["profiles"].append(dict(value["profiles"][0]))
    elif fault == "unapproved-workflow":
        value["queues"][0]["workflow_types"] = ["PrivateWorkflow"]
    else:
        value["namespaces"][0]["queue_binding_refs"] = []
    with pytest.raises(ValidationError):
        target.ApprovedTemporalConfiguration.model_validate(value)


def test_duplicate_keys_and_unknown_fields_are_redacted():
    raw = json.dumps(document()).encode()
    raw = raw[:-1] + b', "schema_version":"secret-input-value"}'
    with pytest.raises(RuntimeError) as error:
        target.load_configuration(environ=environment(raw), client=ObjectClient(raw))
    assert "secret-input-value" not in str(error.value)
    value = document()
    value["browser_namespace"] = "private-secret"
    raw = json.dumps(value).encode()
    with pytest.raises(RuntimeError) as error:
        target.load_configuration(environ=environment(raw), client=ObjectClient(raw))
    assert "private-secret" not in str(error.value)


def test_configure_registers_scoped_inventory_without_health_or_mutation(monkeypatch):
    config = target.ApprovedTemporalConfiguration.model_validate(document())
    monkeypatch.setattr(target, "load_configuration", lambda: config)
    monkeypatch.setattr(target, "ApprovedTemporalReadProvider", lambda profile: profile)
    scopes = []
    def resolve(app, env):
        scopes.append((app, env))
        assert (app, env) == ("application:approved", "environment:validation")
        return "scope:approved"
    service = TemporalOperationsService(MemoryTemporalInventory(), resolve)
    target.configure(service)
    assert set(service.providers) == {"connection:approved"}
    assert service.plan_preparer is None
    assert service.inventory.get("application:approved", "environment:validation", "queue", "queue:approved")
    assert service.inventory.list("application:approved", "environment:validation", "service_view", limit=10) == ([], None)
    assert service.inventory.list("application:other", "environment:validation", "service", limit=10) == ([], None)


def test_configuration_checks_every_scope_before_writing(monkeypatch):
    value = document()
    config = target.ApprovedTemporalConfiguration.model_validate(value)
    monkeypatch.setattr(target, "load_configuration", lambda: config)
    def deny(app, env):
        raise RuntimeError("allocation unavailable")
    inventory = MemoryTemporalInventory()
    service = TemporalOperationsService(inventory, deny)
    with pytest.raises(RuntimeError, match="allocation unavailable"):
        target.configure(service)
    assert inventory._records == {}
    assert service.providers == {}
