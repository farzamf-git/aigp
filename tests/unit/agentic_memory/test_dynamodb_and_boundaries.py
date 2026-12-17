"""DynamoDB ledger request contracts and capability boundaries."""

import ast
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentic_harness.execution.memory import (
    DynamoDBRevisionLedger,
    MemoryRecordDraft,
    MemoryRevision,
    PublicationStatus,
    RevisionConflictError,
)
from agentic_harness.shared.config import AwsEnvironment

ROOT = Path(__file__).parents[3]
PACKAGE = ROOT / "blueprints" / "execution" / "memory" / "src" / "agentic_harness.execution.memory"


class ConditionalFailure(Exception):
    response = {"Error": {"Code": "ConditionalCheckFailedException"}}


class FakeTable:
    def __init__(self):
        self.items = {}
        self.calls = []

    def get_item(self, **request):
        self.calls.append(("get_item", request))
        return {"Item": self.items.get((request["Key"]["logical_id"], request["Key"]["version"]))}

    def put_item(self, **request):
        self.calls.append(("put_item", request))
        key = (request["Item"]["logical_id"], request["Item"]["version"])
        if key in self.items:
            raise ConditionalFailure()
        self.items[key] = request["Item"]

    def update_item(self, **request):
        self.calls.append(("update_item", request))
        key = (request["Key"]["logical_id"], request["Key"]["version"])
        item = self.items[key]
        expected = {
            value
            for name, value in request["ExpressionAttributeValues"].items()
            if name.startswith(":expected")
        }
        if item["status"] not in expected:
            raise ConditionalFailure()
        values = request["ExpressionAttributeValues"]
        item = {
            **item,
            "status": values[":status"],
            "updated_at": values[":updated"],
        }
        if ":record" in values:
            item["provider_record_id"] = values[":record"]
        self.items[key] = item
        return {"Attributes": item}


def test_dynamodb_ledger_uses_injected_table_and_conditional_writes():
    table = FakeTable()
    ledger = DynamoDBRevisionLedger("ledger", table=table)
    revision = MemoryRevision(
        logical_id="fact-1",
        version=1,
        draft=MemoryRecordDraft(
            request_identifier="request_1",
            namespace="/shared/facts",
            content="verified fact",
        ),
    )
    ledger.put(revision)
    with pytest.raises(RevisionConflictError):
        ledger.put(revision)

    confirmed = ledger.transition(
        "fact-1",
        1,
        expected=frozenset({PublicationStatus.PENDING}),
        status=PublicationStatus.CONFIRMED,
        provider_record_id="mem-" + "a" * 36,
    )
    assert confirmed.status == PublicationStatus.CONFIRMED
    assert confirmed.provider_record_id == "mem-" + "a" * 36
    assert table.calls[0][1]["ConditionExpression"].startswith("attribute_not_exists")


def test_dynamodb_ledger_materializes_ttl_epoch_for_expiring_revisions():
    table = FakeTable()
    ledger = DynamoDBRevisionLedger("ledger", table=table)
    expires_at = datetime(2026, 9, 2, 12, 30, tzinfo=UTC)

    ledger.put(
        MemoryRevision(
            logical_id="fact-expiring",
            version=1,
            draft=MemoryRecordDraft(
                request_identifier="request_expiring",
                namespace="/shared/facts",
                content="time-bounded fact",
            ),
            expires_at=expires_at,
        )
    )

    item = table.calls[0][1]["Item"]
    assert datetime.fromisoformat(item["expires_at"].replace("Z", "+00:00")) == expires_at
    assert item["expires_at_epoch"] == int(expires_at.timestamp())
    restored = ledger.get("fact-expiring", 1)
    assert restored is not None
    assert restored.expires_at == expires_at


def test_dynamodb_ledger_accepts_shared_aws_environment():
    environment = AwsEnvironment(
        region="ap-southeast-1",
        endpoint_url="https://dynamodb.internal",
    )
    ledger = DynamoDBRevisionLedger("ledger", region_name=environment)

    assert ledger._region_name == "ap-southeast-1"
    assert ledger._resource_kwargs == {
        "region_name": "ap-southeast-1",
        "endpoint_url": "https://dynamodb.internal",
    }


def test_package_has_no_forbidden_imports_or_top_level_boto3_import():
    forbidden_roots = {
        "app",
        "agentic",
        "configs",
        "deploy",
        "tools",
        "scripts",
        "agentic_harness.shared.identity",
        "agentic_harness.shared.observability",
        "agentic_harness.shared.prompts",
        "agentic_harness.governance.guardrails",
    }
    violations = []
    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = {alias.name.split(".")[0] for alias in node.names}
                violations.extend(
                    (str(path.relative_to(PACKAGE)), name) for name in names & forbidden_roots
                )
                if "boto3" in names and isinstance(getattr(node, "parent", None), ast.Module):
                    violations.append((str(path.relative_to(PACKAGE)), "top-level boto3"))
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                if root in forbidden_roots:
                    violations.append((str(path.relative_to(PACKAGE)), root))

        for node in tree.body:
            if isinstance(node, ast.Import) and any(alias.name == "boto3" for alias in node.names):
                violations.append((str(path.relative_to(PACKAGE)), "top-level boto3"))
            if isinstance(node, ast.ImportFrom) and node.module == "boto3":
                violations.append((str(path.relative_to(PACKAGE)), "top-level boto3"))
    assert violations == []
