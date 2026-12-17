"""The Control masking route's CloudWatch Logs calls (T-obs-2, decision S5): put the data protection policy on a
platform prompt log group, then read it back. The identifiers come from target-observability.yaml masking."""
from __future__ import annotations

import json


def masking_policy(identifiers: tuple[str, ...]) -> dict:
    """Audit finds, Deidentify masks: the AWS::Logs data protection policy shape (Version 2021-06-01)."""
    names = list(identifiers)
    return {"Name": "aigp-prompt-log-masking", "Version": "2021-06-01", "Statement": [
        {"Sid": "audit", "DataIdentifier": names, "Operation": {"Audit": {"FindingsDestination": {}}}},
        {"Sid": "mask", "DataIdentifier": names, "Operation": {"Deidentify": {"MaskConfig": {}}}}]}


def _read(client, log_group: str) -> dict | None:
    document = client.get_data_protection_policy(logGroupIdentifier=log_group).get("policyDocument")
    return json.loads(document) if document else None


def apply_masking(log_group: str, identifiers: tuple[str, ...], client=None) -> tuple[dict | None, dict | None]:
    """Returns (before, after): the live policy read before the put and read back after it."""
    if client is None:
        import boto3

        from agentic_harness.shared.aws import sdk_config
        from aigp_console_api.observability_plane import ObserverConfig

        client = boto3.client("logs", region_name=ObserverConfig.from_environment().region,
                              config=sdk_config(connect_timeout=3, read_timeout=5))
    before = _read(client, log_group)
    client.put_data_protection_policy(logGroupIdentifier=log_group,
                                      policyDocument=json.dumps(masking_policy(identifiers)))
    return before, _read(client, log_group)


__all__ = ["apply_masking", "masking_policy"]
