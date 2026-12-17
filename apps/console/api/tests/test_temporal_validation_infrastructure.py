"""Controlled TLS boundary probes; a native service result is recorded separately."""

from __future__ import annotations

import importlib
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import grpc
import pytest
import yaml

pytest.importorskip("temporalio", reason="needs the optional temporal extra (uv sync --all-extras)")

from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import (
    DescribeNamespaceRequest,
    DescribeNamespaceResponse,
    GetSystemInfoRequest,
    GetSystemInfoResponse,
    GetWorkflowExecutionHistoryRequest,
    PollWorkflowTaskQueueRequest,
    QueryWorkflowRequest,
    StartWorkflowExecutionRequest,
)

INFRA = Path(__file__).resolve().parents[2] / "infra"


@pytest.fixture
def modules(monkeypatch):
    monkeypatch.syspath_prepend(str(INFRA / "temporal_validation"))
    result = {name: importlib.import_module(name) for name in ("proxy", "certificates", "probe", "manage")}
    monkeypatch.setattr(result["manage"], "ACCOUNT", "123456789012")
    monkeypatch.setattr(result["manage"], "REGION", "us-west-2")
    return result


def test_exact_verified_certificate_scope_role_and_read_methods(modules):
    allowed = modules["proxy"].authorized
    assert allowed("GetSystemInfo", GetSystemInfoRequest(), "aigp-validation-a:reader")
    request = DescribeNamespaceRequest(namespace="aigp-validation-a")
    assert allowed("DescribeNamespace", request, "aigp-validation-a:reader")
    for identity in ("aigp-validation-b:reader", "aigp-validation-a:admin", "unknown", None):
        assert not allowed("DescribeNamespace", request, identity)
    assert not allowed("StartWorkflowExecution", StartWorkflowExecutionRequest(
        namespace="aigp-validation-a"), "aigp-validation-a:reader")
    assert not allowed("RegisterNamespace", request, "aigp-validation-a:worker")


def test_minimal_deployed_runtime_imports_without_local_certificate_issuer_dependency():
    code = f"""
import importlib.abc,sys
class MinimalRuntime(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if (name == 'cryptography' or name.startswith('cryptography.')
                or name == 'google.api' or name.startswith('google.api.')):
            raise ModuleNotFoundError('Owner-only issuer/optional Google annotations are absent')
sys.meta_path.insert(0,MinimalRuntime())
sys.path.insert(0,{str(INFRA / 'temporal_validation')!r})
import certificates,setup,proxy,probe,worker
assert certificates.SERVER_NAME == 'aigp-temporal-validation.internal'
assert not any(name == 'cryptography' or name.startswith('cryptography.')
               or name == 'google.api' or name.startswith('google.api.') for name in sys.modules)
"""
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_certificate_validity_uses_explicit_authoritative_aws_issue_time(modules):
    from cryptography import x509

    authoritative = datetime(2026, 10, 22, 5, 32, tzinfo=UTC)
    values = modules["certificates"].material(now=authoritative)
    for name, raw in values.items():
        if "-key.pem" in name:
            continue
        certificate = x509.load_pem_x509_certificate(raw)
        assert certificate.not_valid_before_utc == authoritative - timedelta(minutes=5)
        assert certificate.not_valid_after_utc == authoritative + timedelta(hours=48)
    with pytest.raises(ValueError, match="timezone aware"):
        modules["certificates"].material(now=datetime(2026, 10, 22, 5, 32))


def test_worker_queue_history_and_query_bounds(modules):
    allowed = modules["proxy"].authorized
    assert allowed("GetWorkflowExecutionHistory",
                   GetWorkflowExecutionHistoryRequest(namespace="aigp-validation-a", wait_new_event=True),
                   "aigp-validation-a:worker")
    request = PollWorkflowTaskQueueRequest(
        namespace="aigp-validation-a", task_queue=TaskQueue(name="aigp-validation-b"))
    assert not allowed("PollWorkflowTaskQueue", request, "aigp-validation-a:worker")
    request.task_queue.name = "sticky-private-label"
    request.task_queue.kind = 2
    request.task_queue.normal_name = "aigp-validation-a"
    assert allowed("PollWorkflowTaskQueue", request, "aigp-validation-a:worker")
    for request in (
        GetWorkflowExecutionHistoryRequest(namespace="aigp-validation-a", maximum_page_size=257),
        GetWorkflowExecutionHistoryRequest(namespace="aigp-validation-a", wait_new_event=True),
        QueryWorkflowRequest(namespace="aigp-validation-a"),
    ):
        method = "QueryWorkflow" if isinstance(request, QueryWorkflowRequest) else "GetWorkflowExecutionHistory"
        assert not allowed(method, request, "aigp-validation-a:reader")


def test_tls_requires_certificate_and_namespace_reader_cannot_write_or_cross_scope(modules, tmp_path):
    proxy, certificates, probe = (modules[name] for name in ("proxy", "certificates", "probe"))
    material = tmp_path / "material"
    certificates.write_material(material)
    forwarded = []

    def system(request, context):
        forwarded.append("system")
        return GetSystemInfoResponse(server_version="controlled-validation-backend")

    def describe(request, context):
        forwarded.append(request.namespace)
        return DescribeNamespaceResponse()

    backend = grpc.server(ThreadPoolExecutor(2))
    backend.add_generic_rpc_handlers((grpc.method_handlers_generic_handler(proxy.SERVICE, {
        "GetSystemInfo": grpc.unary_unary_rpc_method_handler(
            system, request_deserializer=GetSystemInfoRequest.FromString,
            response_serializer=lambda x: x.SerializeToString(),
        ),
        "DescribeNamespace": grpc.unary_unary_rpc_method_handler(
            describe, request_deserializer=DescribeNamespaceRequest.FromString,
            response_serializer=lambda x: x.SerializeToString(),
        ),
    }),))
    backend_port = backend.add_insecure_port("127.0.0.1:0")
    backend.start()
    edge, channel, edge_port = proxy.build_server(
        backend_address=f"127.0.0.1:{backend_port}", listen_address="127.0.0.1:0",
        server_key=(material / "server-key.pem").read_bytes(),
        server_certificate=(material / "server.pem").read_bytes(),
        client_ca=(material / "ca.pem").read_bytes(),
    )
    edge.start()
    try:
        assert probe.negative_probes(f"127.0.0.1:{edge_port}", material) == {
            "anonymous_denied": True, "reader_write_denied": True, "cross_namespace_denied": True,
        }
        assert forwarded == []
        credentials = grpc.ssl_channel_credentials(
            root_certificates=(material / "ca.pem").read_bytes(),
            private_key=(material / "a-reader-key.pem").read_bytes(),
            certificate_chain=(material / "a-reader.pem").read_bytes(),
        )
        with grpc.secure_channel(f"127.0.0.1:{edge_port}", credentials,
                                 options=[("grpc.ssl_target_name_override", certificates.SERVER_NAME)]) as reader:
            call = reader.unary_unary(
                f"/{proxy.SERVICE}/DescribeNamespace",
                request_serializer=lambda x: x.SerializeToString(),
                response_deserializer=DescribeNamespaceResponse.FromString,
            )
            call(DescribeNamespaceRequest(namespace="aigp-validation-a"), timeout=3)
        assert forwarded == ["aigp-validation-a"]
    finally:
        edge.stop(0).wait()
        channel.close()
        backend.stop(0).wait()


def test_validation_template_has_one_owned_compute_closed_ingress_and_no_identity_changes():
    template = yaml.load((INFRA / "templates" / "temporal-validation.yaml").read_text(), Loader=yaml.BaseLoader)
    resources = template["Resources"]
    assert [row["Type"] for row in resources.values()].count("AWS::EC2::Instance") == 1
    instance = resources["ValidationInstance"]["Properties"]
    assert instance["InstanceType"] == "t3.medium"
    assert instance["MetadataOptions"]["HttpTokens"] == "required"
    assert instance["BlockDeviceMappings"][0]["Ebs"]["Encrypted"] == "true"
    assert template["Parameters"]["ExposeIngress"]["Default"] == "false"
    assert resources["ValidatedTlsIngress"]["Condition"] == "OpenValidatedTls"
    assert resources["ValidatedTlsIngress"]["Properties"]["FromPort"] == "443"
    assert not any("Cognito" in row["Type"] for row in resources.values())
    assert not any(row["Type"].startswith("AWS::RDS") for row in resources.values())
    assert template["Parameters"]["BundleUrl"]["NoEcho"] == "true"


@pytest.mark.parametrize("change", [
    {"Action": "Remove", "LogicalResourceId": "ValidationInstance"},
    {"Action": "Modify", "LogicalResourceId": "ValidationInstance"},
    {"Action": "Add", "LogicalResourceId": "UnreviewedIdentityProvider"},
])
def test_native_plan_rejects_deletion_replacement_or_unreviewed_resources(modules, tmp_path, monkeypatch, change):
    import json

    manage = modules["manage"]
    (tmp_path / "native.json").write_text(json.dumps({
        "stack_name": "owned-validation", "change_set_id": "reviewed:plan", "bundle_sha256": "1" * 64,
        "account": manage.ACCOUNT, "region": manage.REGION,
    }))

    class Client:
        def describe_change_set(self, **kwargs):
            return {"Status": "CREATE_COMPLETE", "ExecutionStatus": "AVAILABLE",
                    "StackName": "owned-validation", "Changes": [{"ResourceChange": change}]}

    class Session:
        def client(self, name):
            assert name == "cloudformation"
            return Client()

    monkeypatch.setattr(manage, "session", lambda: Session())
    with pytest.raises(RuntimeError, match="only add|unreviewed"):
        manage.inspect_plan(tmp_path)


def test_native_plan_reviews_changes_the_property_values_view_drops(modules, tmp_path, monkeypatch):
    import json

    manage = modules["manage"]
    (tmp_path / "native.json").write_text(json.dumps({
        "stack_name": "owned-validation", "change_set_id": "reviewed:plan", "bundle_sha256": "1" * 64,
        "account": manage.ACCOUNT, "region": manage.REGION,
    }))

    class Client:
        def describe_change_set(self, **kwargs):
            changes = [{"ResourceChange": {"Action": "Add", "LogicalResourceId": "ValidationRole"}}]
            if not kwargs.get("IncludePropertyValues"):
                changes.append({"ResourceChange": {"Action": "Add", "LogicalResourceId": "Unreviewed"}})
            return {"Status": "CREATE_COMPLETE", "ExecutionStatus": "AVAILABLE",
                    "StackName": "owned-validation", "Changes": changes}

    monkeypatch.setattr(manage, "session", lambda: SimpleNamespace(client=lambda name: Client()))
    with pytest.raises(RuntimeError, match="unreviewed"):
        manage.inspect_plan(tmp_path)


def test_owned_stack_validation_rejects_changed_tag_and_account(modules):
    manage = modules["manage"]

    class Client:
        def __init__(self, account, validation_id):
            self.account, self.validation_id = account, validation_id

        def describe_stacks(self, **kwargs):
            return {"Stacks": [{
                "StackId": f"arn:aws:cloudformation:us-west-2:{self.account}:stack/owned/test",
                "Tags": [{"Key": "aigp:validation-id", "Value": self.validation_id}],
            }]}

    receipt = {"stack_name": "owned", "validation_id": "reviewed",
               "account": manage.ACCOUNT, "region": manage.REGION}
    with pytest.raises(RuntimeError, match="ownership"):
        manage.owned_stack(Client(manage.ACCOUNT, "changed"), receipt)
    with pytest.raises(RuntimeError, match="account/region"):
        manage.owned_stack(Client("111111111111", "reviewed"), receipt)


@pytest.mark.parametrize("account,region", [
    (None, None), ("not-an-account", "us-west-2"), ("123456789012", "not-a-region"),
])
def test_missing_or_malformed_deployment_configuration_never_creates_native_client(
    modules, monkeypatch, account, region,
):
    manage = modules["manage"]
    monkeypatch.setattr(manage, "ACCOUNT", account)
    monkeypatch.setattr(manage, "REGION", region)
    monkeypatch.setattr(manage.boto3, "Session", lambda **kwargs: pytest.fail("Native access forbidden"))
    with pytest.raises(ValueError, match="deployment account and region"):
        manage.session()


def test_explicit_foreign_native_account_is_rejected_before_validation_io(modules, monkeypatch):
    manage = modules["manage"]

    class Session:
        def client(self, name):
            assert name == "sts"
            return self

        def get_caller_identity(self):
            return {"Account": "999999999999"}

    monkeypatch.setattr(manage.boto3, "Session", lambda **kwargs: Session())
    with pytest.raises(RuntimeError, match="approved account"):
        manage.session()


@pytest.mark.parametrize("account,region", [
    ("999999999999", "us-west-2"), ("123456789012", "eu-central-1"),
])
def test_changed_saved_deployment_selector_stops_before_any_native_read(
    modules, tmp_path, monkeypatch, account, region,
):
    import json

    manage = modules["manage"]
    (tmp_path / "native.json").write_text(json.dumps({"account": account, "region": region}))
    monkeypatch.setattr(manage, "session", lambda: pytest.fail("Native access forbidden"))
    for action in (manage.inspect_plan, manage.readiness, manage.teardown_plan):
        with pytest.raises(RuntimeError, match="deployment account/region"):
            action(tmp_path)


def test_prepared_bundle_carries_explicit_new_region_without_native_ports(modules, tmp_path):
    import json

    prepare = importlib.import_module("prepare")
    (tmp_path / "prepared.json").write_text(json.dumps({"validation_id": "1" * 32}))
    materials = tmp_path / "material"
    materials.mkdir()
    (materials / "ca.pem").write_text("controlled")
    (tmp_path / "bundle").mkdir()
    prepare.bundle(tmp_path, {"ca.pem": {
        "secret_arn": "arn:aws:secretsmanager:eu-central-1:123456789012:secret:controlled",
        "version_id": "controlled",
    }}, region="eu-central-1")
    assert json.loads((tmp_path / "bundle/host_config.json").read_text())["region"] == "eu-central-1"
