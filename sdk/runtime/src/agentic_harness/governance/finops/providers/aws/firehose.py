"""Amazon Data Firehose append-only usage ledger adapter."""

from __future__ import annotations

import json

from agentic_harness.governance.finops.contracts.models import UsageEvent, model_dump_json_safe
from agentic_harness.governance.finops.providers.aws.errors import provider_error


class FirehoseUsageSink:
    """Write newline-delimited immutable usage facts to Data Firehose."""

    def __init__(
        self,
        delivery_stream_name: str,
        *,
        region_name: str | None = None,
        client=None,
    ) -> None:
        if not delivery_stream_name:
            raise ValueError("delivery_stream_name is required")
        self._stream = delivery_stream_name
        if client is None:
            import boto3

            client = boto3.client("firehose", region_name=region_name)
        self._client = client

    def append(self, event: UsageEvent) -> None:
        data = (
            json.dumps(
                model_dump_json_safe(event),
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        ).encode("utf-8")
        try:
            self._client.put_record(
                DeliveryStreamName=self._stream,
                Record={"Data": data},
            )
        except Exception as error:  # noqa: BLE001 - translate at provider boundary.
            raise provider_error("firehose.PutRecord", error) from error
