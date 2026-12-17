"""AWS audit sinks for direct delivery and durable outbox deployments."""

from __future__ import annotations

from agentic_harness.shared.identity.audit.models import AuditEvent
from agentic_harness.shared.identity.integrations.aws.clients import AwsClientOptions


class FirehoseAuditSink:
    """Write newline-delimited audit JSON to Amazon Data Firehose."""

    def __init__(
        self,
        delivery_stream_name: str,
        *,
        client=None,
        aws_options: AwsClientOptions | None = None,
        session=None,
    ) -> None:
        if client is None:
            client = (aws_options or AwsClientOptions()).client("firehose", session=session)
        self._delivery_stream_name = delivery_stream_name
        self._client = client

    def write(self, event: AuditEvent) -> None:
        self._client.put_record(
            DeliveryStreamName=self._delivery_stream_name,
            Record={"Data": (event.model_dump_json() + "\n").encode("utf-8")},
        )
