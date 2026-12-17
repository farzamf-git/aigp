"""Real SDK/protobuf probes with scope/method denials and independent readback."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path

import grpc
from certificates import SERVER_NAME
from proxy import SERVICE
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import (
    DescribeNamespaceRequest,
    DescribeNamespaceResponse,
    DescribeTaskQueueRequest,
    DescribeWorkerDeploymentRequest,
    GetSystemInfoRequest,
    GetSystemInfoResponse,
    GetWorkflowExecutionHistoryRequest,
    SetWorkerDeploymentCurrentVersionRequest,
    StartWorkflowExecutionRequest,
    StartWorkflowExecutionResponse,
)
from temporalio.client import Client
from temporalio.service import TLSConfig
from workflow import AIGPValidationWorkflow


def negative_probes(address, directory):
    directory = Path(directory)
    ca = (directory / "ca.pem").read_bytes()
    options = [("grpc.ssl_target_name_override", SERVER_NAME)]

    def channel(role=None):
        credentials = grpc.ssl_channel_credentials(
            root_certificates=ca,
            private_key=(directory / (role + "-key.pem")).read_bytes() if role else None,
            certificate_chain=(directory / (role + ".pem")).read_bytes() if role else None,
        )
        return grpc.secure_channel(address, credentials, options=options)

    with channel() as anonymous:
        call = anonymous.unary_unary(
            f"/{SERVICE}/GetSystemInfo", request_serializer=lambda x: x.SerializeToString(),
            response_deserializer=GetSystemInfoResponse.FromString,
        )
        try:
            call(GetSystemInfoRequest(), timeout=2)
        except grpc.RpcError as error:
            if error.code() not in {grpc.StatusCode.UNAVAILABLE, grpc.StatusCode.DEADLINE_EXCEEDED}:
                raise AssertionError("Anonymous TLS returned unexpected status") from None
        else:
            raise AssertionError("Anonymous TLS was accepted")

    with channel("a-reader") as reader:
        for method, request, response in (
            ("DescribeNamespace", DescribeNamespaceRequest(namespace="aigp-validation-b"), DescribeNamespaceResponse),
            ("StartWorkflowExecution", StartWorkflowExecutionRequest(namespace="aigp-validation-a"), StartWorkflowExecutionResponse),
        ):
            call = reader.unary_unary(
                f"/{SERVICE}/{method}", request_serializer=lambda x: x.SerializeToString(),
                response_deserializer=response.FromString,
            )
            try:
                call(request, timeout=3)
            except grpc.RpcError as error:
                if error.code() != grpc.StatusCode.PERMISSION_DENIED:
                    raise AssertionError("Validation boundary returned unexpected status") from None
            else:
                raise AssertionError("Validation certificate boundary was bypassed")
    return {"anonymous_denied": True, "reader_write_denied": True, "cross_namespace_denied": True}


async def client(address, namespace, material_dir, role):
    root = Path(material_dir)
    label = namespace.rsplit("-", 1)[1] + "-" + role
    return await Client.connect(
        address, namespace=namespace, identity=namespace + "-validation-" + role,
        tls=TLSConfig(
            server_root_ca_cert=(root / "ca.pem").read_bytes(), domain=SERVER_NAME,
            client_cert=(root / (label + ".pem")).read_bytes(),
            client_private_key=(root / (label + "-key.pem")).read_bytes(),
        ),
    )


async def exercise(address, material_dir, validation_id, *, configure_routing=False, finish=False):
    results = []
    for suffix in ("a", "b"):
        namespace = "aigp-validation-" + suffix
        scope_ref = "application-environment:validation-" + suffix
        writer = await client(address, namespace, material_dir, "worker")
        if configure_routing:
            # Owner bootstrap only, over plaintext loopback while ingress is closed.
            # This administrative client is never installed in the hosted Console.
            admin = await Client.connect("127.0.0.1:7233", namespace=namespace)
            for _ in range(30):
                try:
                    deployment = await admin.workflow_service.describe_worker_deployment(
                        DescribeWorkerDeploymentRequest(namespace=namespace, deployment_name=namespace))
                    await admin.workflow_service.set_worker_deployment_current_version(
                        SetWorkerDeploymentCurrentVersionRequest(
                            namespace=namespace, deployment_name=namespace, build_id=validation_id,
                            conflict_token=deployment.conflict_token,
                            identity="aigp-validation-bootstrap", allow_no_pollers=False,
                            ignore_missing_task_queues=False,
                        ))
                    break
                except Exception:
                    await asyncio.sleep(1)
            else:
                raise RuntimeError("Validation worker deployment did not register")
        workflow_id = namespace + "-" + validation_id
        try:
            handle = await writer.start_workflow(
                AIGPValidationWorkflow.run, scope_ref, id=workflow_id,
                task_queue=namespace, execution_timeout=timedelta(hours=2),
            )
        except Exception:
            # Only exact existing workflow readback may reconcile a lost launch response.
            handle = writer.get_workflow_handle(workflow_id)
            description = await handle.describe()
            if description.workflow_type != "AIGPValidationWorkflow":
                raise RuntimeError("Validation workflow identity mismatch") from None
        reader = await client(address, namespace, material_dir, "reader")
        observed = reader.get_workflow_handle(workflow_id)
        for _ in range(60):
            state = await observed.query("aigp_status")
            if state == {"state": "WAITING"}:
                break
            await asyncio.sleep(1)
        else:
            raise RuntimeError("Validation workflow did not reach independently observed wait")
        description = await observed.describe()
        history = await reader.workflow_service.get_workflow_execution_history(
            GetWorkflowExecutionHistoryRequest(
                namespace=namespace, execution=description.raw_description.workflow_execution_info.execution,
                maximum_page_size=100, wait_new_event=False,
            ))
        queue = await reader.workflow_service.describe_task_queue(DescribeTaskQueueRequest(
            namespace=namespace, task_queue=TaskQueue(name=namespace), task_queue_type=1,
        ))
        system = await reader.workflow_service.get_system_info(GetSystemInfoRequest())
        completed = False
        if finish:
            await handle.signal("finish")
            result = await asyncio.wait_for(handle.result(), timeout=20)
            if result.get("scope_ref") != scope_ref:
                raise RuntimeError("Validation activity result scope mismatch")
            completed = True
        results.append({
            "application_ref": "application:validation-" + suffix,
            "scope_ref": scope_ref, "environment": "environment:validation",
            "namespace": namespace, "task_queue": namespace,
            "workflow_id": workflow_id, "run_id": description.run_id,
            "workflow_type": description.workflow_type, "server_version": system.server_version,
            "state": "COMPLETE" if completed else state["state"],
            "history_event_types": [event.event_type for event in history.history.events],
            "poller_identities": [poller.identity for poller in queue.pollers],
            "coverage": "generic-validation-workflow-only",
        })
    return results
