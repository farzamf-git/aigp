"""Dependency-light Runtime usage processor contracts."""

from __future__ import annotations

import base64
import json
from decimal import Decimal

from agentic_harness.governance.finops.providers.aws import runtime_processor


def _record() -> dict:
    return {
        "event_timestamp": "2026-09-22T12:00:00Z",
        "resource_arn": ("arn:aws:bedrock-agentcore:us-west-2:111122223333:runtime/app_supervisor"),
        "session.id": "session-1",
        "agent.runtime.vcpu.hours.used": "0.25",
        "agent.runtime.memory.gb_hours.used": "1.5",
    }


def _inventory() -> dict:
    return {
        "attribution_json": json.dumps(
            {
                "aws_account_id": "111122223333",
                "aws_region": "us-west-2",
                "runtime_arn": _record()["resource_arn"],
                "runtime_version": "7",
                "runtime_endpoint": "DEFAULT",
                "platform_version": "V2",
                "compute_type": "microvm",
            }
        ),
        "rates": {
            "runtime_vcpu_hours": Decimal("0.1276"),
            "runtime_memory_gb_hours": Decimal("0.0169"),
        },
        "rate_card_version": "aws-public-us-east-1@2026-09-22",
    }


def test_processor_prices_official_usage_log_fields() -> None:
    assert runtime_processor._actual_amount(  # noqa: SLF001
        _record(),
        _inventory(),
    ) == Decimal("0.05725")


def test_processor_decodes_vended_json_and_builds_enriched_usage_event() -> None:
    encoded = base64.b64encode(json.dumps(_record()).encode()).decode()
    decoded = runtime_processor._decode_record(encoded)  # noqa: SLF001
    reservation = {
        "allocation": {
            "application": "example-agent",
            "environment": "prod",
            "use_case": "consumer-runtime",
            "tenant_ref": "tenant-ref",
        }
    }

    event = runtime_processor._usage_event(  # noqa: SLF001
        decoded,
        _inventory(),
        reservation,
        Decimal("0.05725"),
        outcome="reconciled",
    )

    assert event["resource_ref"] == _record()["resource_arn"]
    assert event["invocation_ref"] == "session-1"
    assert event["quantities"] == {
        "runtime_vcpu_hours": Decimal("0.25"),
        "runtime_memory_gb_hours": Decimal("1.5"),
    }
    assert event["estimate"]["amount"] == Decimal("0.05725")
    assert event["allocation"]["tenant_ref"] == "tenant-ref"


def test_processor_flattens_official_otel_resource_and_record_attributes() -> None:
    record = _record()
    encoded = base64.b64encode(
        json.dumps(
            {
                "resource": {
                    "attributes": {
                        "resource_arn": record["resource_arn"],
                    }
                },
                "attributes": {
                    "session.id": record["session.id"],
                },
                "body": {
                    "agent.runtime.vcpu.hours.used": "0.25",
                    "agent.runtime.memory.gb_hours.used": "1.5",
                },
            }
        ).encode()
    ).decode()

    decoded = runtime_processor._decode_record(encoded)  # noqa: SLF001
    assert decoded["resource_arn"] == record["resource_arn"]
    assert decoded["session.id"] == record["session.id"]
    assert decoded["agent.runtime.vcpu.hours.used"] == "0.25"
    assert decoded["agent.runtime.memory.gb_hours.used"] == "1.5"
