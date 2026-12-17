"""Optional Temporal compatibility and transport adapters."""

from agentic_harness.execution.durable.backends.temporal.activities import ActivityPolicy
from agentic_harness.execution.durable.backends.temporal.client import (
    start_workflow,
    start_workflow_sync,
)
from agentic_harness.execution.durable.backends.temporal.connection import (
    connect_kwargs,
    tracing_interceptors,
)
from agentic_harness.execution.durable.backends.temporal.messaging import (
    TEMPORAL_CONTINUATION_MEMO_KEY,
    continuation_memo,
)
from agentic_harness.execution.durable.backends.temporal.security import (
    EncryptionCodec,
    data_converter,
    encryption_codec,
    resolve_aes_key,
    rpc_metadata,
    tls_config,
)
from agentic_harness.execution.durable.backends.temporal.versioning import WorkerRelease
from agentic_harness.execution.durable.backends.temporal.worker import (
    run_worker,
    start_health_server,
)

__all__ = [
    "ActivityPolicy",
    "EncryptionCodec",
    "TEMPORAL_CONTINUATION_MEMO_KEY",
    "WorkerRelease",
    "connect_kwargs",
    "continuation_memo",
    "data_converter",
    "encryption_codec",
    "resolve_aes_key",
    "rpc_metadata",
    "run_worker",
    "start_health_server",
    "start_workflow",
    "start_workflow_sync",
    "tls_config",
    "tracing_interceptors",
]
