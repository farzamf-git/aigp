"""Validation-only Temporal gRPC edge: mTLS, exact namespaces, bounded methods.

The real development Temporal server listens on loopback. This edge deliberately
does not implement a general enterprise Temporal authorizer or expose an HTTP UI.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import grpc
from temporalio.api.workflowservice import v1 as workflow_api

SERVICE = "temporal.api.workflowservice.v1.WorkflowService"
READ_METHODS = frozenset({
    "GetSystemInfo", "DescribeNamespace", "DescribeWorkflowExecution",
    "GetWorkflowExecutionHistory", "DescribeTaskQueue", "ListWorkflowExecutions",
    "ListOpenWorkflowExecutions", "ListClosedWorkflowExecutions", "CountWorkflowExecutions",
    "QueryWorkflow", "DescribeWorkerDeployment", "DescribeWorkerDeploymentVersion",
    "ListWorkerDeployments",
})
WORKER_METHODS = READ_METHODS | frozenset({
    "StartWorkflowExecution", "PollWorkflowTaskQueue", "RespondWorkflowTaskCompleted",
    "RespondWorkflowTaskFailed", "PollActivityTaskQueue", "RespondActivityTaskCompleted",
    "RespondActivityTaskFailed", "RespondActivityTaskCanceled", "RecordActivityTaskHeartbeat",
    "RespondQueryTaskCompleted", "SignalWorkflowExecution", "RequestCancelWorkflowExecution",
    "TerminateWorkflowExecution", "RecordWorkerHeartbeat",
})
NAMESPACES = frozenset({"aigp-validation-a", "aigp-validation-b"})
WORKFLOW_TYPE = "AIGPValidationWorkflow"
SAFE_QUERY = "aigp_status"
MAX_MESSAGE = 4 * 1024 * 1024


def authorized(method, request, common_name):
    """Certificate labels come from verified TLS, never request metadata."""
    if not isinstance(common_name, str):
        return False
    namespace, separator, role = common_name.rpartition(":")
    if not separator or namespace not in NAMESPACES or role not in {"reader", "worker"}:
        return False
    methods = READ_METHODS if role == "reader" else WORKER_METHODS
    if method not in methods:
        return False
    if method == "GetSystemInfo":
        return True
    if getattr(request, "namespace", None) != namespace:
        return False
    if method == "QueryWorkflow" and request.query.query_type != SAFE_QUERY:
        return False
    if method == "GetWorkflowExecutionHistory":
        if role == "reader" and request.wait_new_event or request.maximum_page_size > 256:
            return False
    if method.startswith("List") and getattr(request, "page_size", 0) > 100:
        return False
    if method == "StartWorkflowExecution":
        if (request.workflow_type.name != WORKFLOW_TYPE
                or request.task_queue.name != namespace
                or not request.workflow_id.startswith(namespace + "-")):
            return False
    if method in {"PollWorkflowTaskQueue", "PollActivityTaskQueue"}:
        queue = request.task_queue
        if queue.name != namespace and not (
            method == "PollWorkflowTaskQueue" and queue.kind == 2 and queue.normal_name == namespace
        ):
            return False
    if method == "DescribeTaskQueue" and request.task_queue.name != namespace:
        return False
    return True


def handler(backend):
    methods = {}
    # The SDK's public request/response messages are part of its runtime closure.
    # Optional full service descriptors require separate Google annotation
    # packages and are unnecessary for this closed unary method allowlist.
    for method in sorted(WORKER_METHODS):
        request_type = getattr(workflow_api, method + "Request")
        response_type = getattr(workflow_api, method + "Response")
        upstream = backend.unary_unary(
            f"/{SERVICE}/{method}",
            request_serializer=lambda value: value.SerializeToString(),
            response_deserializer=response_type.FromString,
        )

        def forward(request, context, *, name=method, call=upstream):
            names = context.auth_context().get("x509_common_name", ())
            try:
                common_name = names[0].decode("utf-8") if len(names) == 1 else None
            except UnicodeError:
                common_name = None
            if not authorized(name, request, common_name):
                context.abort(grpc.StatusCode.PERMISSION_DENIED, "VALIDATION_SCOPE_OR_METHOD_DENIED")
            if name == "GetWorkflowExecutionHistory" and request.maximum_page_size == 0:
                request.maximum_page_size = 256
            timeout = min(context.time_remaining() or 65, 65)
            try:
                return call(request, timeout=timeout)
            except grpc.RpcError as error:
                # Never reflect upstream payloads, credentials or native errors.
                context.abort(error.code(), "VALIDATION_UPSTREAM_UNAVAILABLE")

        methods[method] = grpc.unary_unary_rpc_method_handler(
            forward, request_deserializer=request_type.FromString,
            response_serializer=lambda value: value.SerializeToString(),
        )
    return grpc.method_handlers_generic_handler(SERVICE, methods)


def build_server(*, backend_address, listen_address, server_key, server_certificate, client_ca):
    if not backend_address.startswith("127.0.0.1:"):
        raise ValueError("Validation backend must remain on loopback")
    backend = grpc.insecure_channel(backend_address, options=[
        ("grpc.max_receive_message_length", MAX_MESSAGE),
        ("grpc.max_send_message_length", MAX_MESSAGE),
    ])
    server = grpc.server(ThreadPoolExecutor(max_workers=32), options=[
        ("grpc.max_receive_message_length", MAX_MESSAGE),
        ("grpc.max_send_message_length", MAX_MESSAGE),
    ])
    server.add_generic_rpc_handlers((handler(backend),))
    credentials = grpc.ssl_server_credentials(
        ((server_key, server_certificate),), root_certificates=client_ca,
        require_client_auth=True,
    )
    port = server.add_secure_port(listen_address, credentials)
    if not port:
        backend.close()
        raise RuntimeError("Validation TLS listener unavailable")
    return server, backend, port


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text())
    server, backend, _ = build_server(
        backend_address="127.0.0.1:7233", listen_address="0.0.0.0:443",
        server_key=Path(config["server_key"]).read_bytes(),
        server_certificate=Path(config["server_certificate"]).read_bytes(),
        client_ca=Path(config["client_ca"]).read_bytes(),
    )
    server.start()
    try:
        server.wait_for_termination()
    finally:
        server.stop(2).wait()
        backend.close()


if __name__ == "__main__":
    main()
