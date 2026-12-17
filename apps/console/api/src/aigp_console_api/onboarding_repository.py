"""Scoped onboarding persistence with atomic conditional command transactions."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import RLock
from typing import Protocol

from fastapi import HTTPException
from pydantic import BaseModel

from aigp_console_api.onboarding_contracts import ArtifactRef, canonical_bytes


@dataclass(frozen=True)
class Write:
    scope_ref: str
    kind: str
    ref: str
    value: BaseModel
    expected_revision: int | None = None


@dataclass(frozen=True)
class Check:
    """Check absence or an exact revision without changing the record."""

    scope_ref: str
    kind: str
    ref: str
    expected_revision: int | None = None

    def __post_init__(self):
        if self.expected_revision is not None and (
            type(self.expected_revision) is not int or self.expected_revision < 1
        ):
            raise ValueError("A transaction check requires a positive integer revision")


class OnboardingRepository(Protocol):
    def get(self, scope_ref: str, kind: str, ref: str, model): ...
    def list(self, scope_ref: str, kind: str, model, *, limit: int = 100): ...
    def page(self, scope_ref: str, kind: str, model, *, limit: int = 25, after=None): ...
    def transaction(self, writes: tuple[Write | Check, ...]) -> None: ...
    def insert(self, scope_ref: str, kind: str, ref: str, value: BaseModel) -> None: ...
    def replace(self, scope_ref: str, kind: str, ref: str, value: BaseModel,
                expected_revision: int) -> None: ...
    def put_artifact(self, scope_ref: str, artifact: ArtifactRef, content: bytes) -> None: ...
    def get_artifact(self, scope_ref: str, artifact: ArtifactRef) -> bytes: ...


def conflict():
    return HTTPException(409, {
        "code": "revision_conflict", "message": "The record changed. Reload and retry.",
        "retriable": False, "owning_capability": "onboarding",
    })


def validate_key(scope_ref, kind, ref):
    if not scope_ref or not ref or len(scope_ref.encode()) > 512 or len(ref.encode()) > 512:
        raise HTTPException(422, "Onboarding reference exceeds its storage limit.")
    if not kind or not all(c.isalnum() or c in "-_" for c in kind) or len(kind) > 64:
        raise ValueError("Unregistered record kind")


def validate_transaction(writes):
    if not 1 <= len(writes) <= 100:
        raise ValueError("Atomic transaction must contain 1 to 100 actions")
    keys = set()
    for write in writes:
        if not isinstance(write, (Write, Check)):
            raise ValueError("A transaction requires registered writes or checks")
        validate_key(write.scope_ref, write.kind, write.ref)
        key = (write.scope_ref, write.kind, write.ref)
        if key in keys:
            raise ValueError("A transaction cannot target a key twice")
        keys.add(key)
        if isinstance(write, Write):
            if getattr(write.value, "scope_ref", write.scope_ref) != write.scope_ref:
                raise ValueError("Record scope does not match its partition")
            if getattr(write.value, "ref", write.ref) != write.ref:
                raise ValueError("Record reference does not match its key")


def verify_artifact(artifact, content):
    if len(content) != artifact.size_bytes or "sha256:" + hashlib.sha256(content).hexdigest() != artifact.digest:
        raise HTTPException(409, "Artifact bytes differ from the approved inventory.")


class MemoryOnboardingRepository:
    """Detached, transactional reference implementation for local use."""

    def __init__(self):
        self.lock = RLock()
        self.records = {}
        self.artifacts = {}

    def get(self, scope_ref, kind, ref, model):
        validate_key(scope_ref, kind, ref)
        with self.lock:
            data = self.records.get((scope_ref, kind, ref))
            return None if data is None else model.model_validate_json(data)

    def page(self, scope_ref, kind, model, *, limit=25, after=None):
        validate_key(scope_ref, kind, after or "page")
        if not 1 <= limit <= 100:
            raise HTTPException(422, "Page size must be between 1 and 100.")
        with self.lock:
            keys = sorted(ref for scope, stored_kind, ref in self.records
                          if scope == scope_ref and stored_kind == kind and (after is None or ref > after))
            selected = keys[:limit]
            return ([model.model_validate_json(self.records[(scope_ref, kind, ref)]) for ref in selected],
                    selected[-1] if len(keys) > limit else None)

    def list(self, scope_ref, kind, model, *, limit=100):
        return self.page(scope_ref, kind, model, limit=limit)[0]

    def transaction(self, writes):
        validate_transaction(writes)
        prepared = {}
        with self.lock:
            for write in writes:
                key = (write.scope_ref, write.kind, write.ref)
                current = self.records.get(key)
                if ((write.expected_revision is None and current is not None)
                        or (write.expected_revision is not None and (
                            current is None or json.loads(current)["revision"] != write.expected_revision))):
                    raise conflict()
                if isinstance(write, Check):
                    continue
                # Serializing all records before committing prevents partial state on bad JSON.
                prepared[key] = canonical_bytes(write.value)
            self.records.update(prepared)

    def insert(self, scope_ref, kind, ref, value):
        self.transaction((Write(scope_ref, kind, ref, value),))

    def replace(self, scope_ref, kind, ref, value, expected_revision):
        self.transaction((Write(scope_ref, kind, ref, value, expected_revision),))

    def put_artifact(self, scope_ref, artifact, content):
        verify_artifact(artifact, content)
        key = (scope_ref, artifact.artifact_ref)
        with self.lock:
            old = self.artifacts.get(key)
            if old is not None and old != content:
                raise conflict()
            self.artifacts[key] = bytes(content)

    def get_artifact(self, scope_ref, artifact):
        with self.lock:
            content = self.artifacts.get((scope_ref, artifact.artifact_ref))
        if content is None:
            raise HTTPException(404, "Artifact is unavailable in this scope.")
        verify_artifact(artifact, content)
        return bytes(content)


class DynamoOnboardingRepository:
    """Use scoped partitions and conditional transactions; never scan the table."""

    def __init__(self, table_name, *, client=None, region_name=None, artifact_store=None):
        if client is None:
            import boto3

            from agentic_harness.shared.aws import RetryMode, sdk_config
            client = boto3.client("dynamodb", region_name=region_name, config=sdk_config(connect_timeout=3, read_timeout=5, mode=RetryMode.STANDARD, max_attempts=3))
        self.client, self.table_name, self.artifact_store = client, table_name, artifact_store

    @staticmethod
    def partition(scope_ref):
        return "ONBOARDING#" + hashlib.sha256(scope_ref.encode()).hexdigest()

    @staticmethod
    def sort_key(kind, ref):
        return kind + "#" + ref

    def key(self, scope_ref, kind, ref):
        validate_key(scope_ref, kind, ref)
        return {"pk": {"S": self.partition(scope_ref)}, "sk": {"S": self.sort_key(kind, ref)}}

    def get(self, scope_ref, kind, ref, model):
        result = self.client.get_item(TableName=self.table_name, Key=self.key(scope_ref, kind, ref),
                                      ConsistentRead=True)
        item = result.get("Item")
        return None if item is None else self._decode_record(scope_ref, item, model)

    def _decode_record(self, scope_ref, item, model):
        if "record_artifact" in item:
            artifact = ArtifactRef.model_validate_json(item["record_artifact"]["S"])
            result = model.model_validate_json(self.get_artifact(scope_ref, artifact))
        else:
            result = model.model_validate_json(item["document"]["S"])
        if (result.scope_ref != scope_ref
                or "revision" in item and result.revision != int(item["revision"]["N"])):
            raise HTTPException(409, "Scoped record metadata requires reconciliation.")
        return result

    def page(self, scope_ref, kind, model, *, limit=25, after=None):
        validate_key(scope_ref, kind, after or "page")
        if not 1 <= limit <= 100:
            raise HTTPException(422, "Page size must be between 1 and 100.")
        args = dict(
            TableName=self.table_name, ConsistentRead=True, Limit=limit,
            KeyConditionExpression="pk = :pk AND begins_with(sk, :kind)",
            ExpressionAttributeValues={":pk": {"S": self.partition(scope_ref)},
                                       ":kind": {"S": kind + "#"}},
        )
        if after is not None:
            args["ExclusiveStartKey"] = self.key(scope_ref, kind, after)
        result = self.client.query(**args)
        items = [self._decode_record(scope_ref, item, model) for item in result.get("Items", [])]
        last = result.get("LastEvaluatedKey", {}).get("sk", {}).get("S")
        return items, None if last is None else last[len(kind) + 1:]

    def list(self, scope_ref, kind, model, *, limit=100):
        return self.page(scope_ref, kind, model, limit=limit)[0]

    def transaction(self, writes):
        validate_transaction(writes)
        entries, transaction_bytes = [], 0
        for write in writes:
            key = self.key(write.scope_ref, write.kind, write.ref)
            if isinstance(write, Check):
                check = {"TableName": self.table_name, "Key": key,
                         "ConditionExpression": "attribute_not_exists(pk)"}
                if write.expected_revision is not None:
                    check.update(
                        ConditionExpression="#revision = :expected",
                        ExpressionAttributeNames={"#revision": "revision"},
                        ExpressionAttributeValues={":expected": {"N": str(write.expected_revision)}},
                    )
                entries.append({"ConditionCheck": check})
                continue
            content = canonical_bytes(write.value)
            item = {**key, "revision": {"N": str(write.value.revision)}}
            if len(content) > 32 * 1024:
                artifact = ArtifactRef(
                    artifact_ref="record-metadata:" + hashlib.sha256(content).hexdigest(),
                    digest="sha256:" + hashlib.sha256(content).hexdigest(),
                    media_type="application/json", size_bytes=len(content),
                    schema_ref="schema:onboarding-persisted-record",
                    publisher_ref="service:aigp-onboarding",
                )
                self.put_artifact(write.scope_ref, artifact, content)
                persisted_content = canonical_bytes(artifact)
                item["record_artifact"] = {"S": persisted_content.decode()}
            else:
                persisted_content = content
                item["document"] = {"S": content.decode()}
            transaction_bytes += len(persisted_content) + 1024
            if transaction_bytes > 4 * 1024 * 1024:
                raise HTTPException(422, "Atomic metadata exceeds the transaction limit.")
            put = {"TableName": self.table_name, "Item": item,
                   "ConditionExpression": "attribute_not_exists(pk)"}
            if write.expected_revision is not None:
                put.update(ConditionExpression="#revision = :expected",
                           ExpressionAttributeNames={"#revision": "revision"},
                           ExpressionAttributeValues={":expected": {"N": str(write.expected_revision)}})
            entries.append({"Put": put})
        try:
            self.client.transact_write_items(TransactItems=entries)
        except Exception as error:
            response = getattr(error, "response", {})
            code = response.get("Error", {}).get("Code")
            reasons = response.get("CancellationReasons", ())
            if (code == "ConditionalCheckFailedException"
                    or code == "TransactionCanceledException"
                    and any(reason.get("Code") == "ConditionalCheckFailed" for reason in reasons)):
                raise conflict() from error
            # Throttling, IAM failures and unknown transaction outcome are not
            # evidence of a stale revision. Preserve retry/reconciliation semantics.
            raise HTTPException(503, {
                "code": "onboarding_storage_unavailable",
                "message": "The durable command outcome requires reconciliation before retry.",
                "retriable": True,
            }) from error

    def insert(self, scope_ref, kind, ref, value):
        self.transaction((Write(scope_ref, kind, ref, value),))

    def replace(self, scope_ref, kind, ref, value, expected_revision):
        self.transaction((Write(scope_ref, kind, ref, value, expected_revision),))

    def put_artifact(self, scope_ref, artifact, content):
        if self.artifact_store is None:
            raise HTTPException(503, "Trusted artifact storage is not configured.")
        verify_artifact(artifact, content)
        self.artifact_store.put(scope_ref, artifact, content)

    def get_artifact(self, scope_ref, artifact):
        if self.artifact_store is None:
            raise HTTPException(503, "Trusted artifact storage is not configured.")
        content = self.artifact_store.get(scope_ref, artifact)
        verify_artifact(artifact, content)
        return content


class S3OnboardingArtifactStore:
    """Inventory-backed immutable objects, conditional writes and bounded reads."""

    def __init__(self, bucket, *, client=None, region_name=None):
        if client is None:
            import boto3
            client = boto3.client("s3", region_name=region_name)
        self.client, self.bucket = client, bucket

    def key(self, scope, artifact):
        return "onboarding/" + hashlib.sha256(scope.encode()).hexdigest() + "/" + hashlib.sha256(artifact.artifact_ref.encode()).hexdigest()

    def put(self, scope, artifact, content):
        verify_artifact(artifact, content)
        try:
            self.client.put_object(
                Bucket=self.bucket, Key=self.key(scope, artifact), Body=content,
                ContentType=artifact.media_type, IfNoneMatch="*",
                Metadata={"sha256": artifact.digest.removeprefix("sha256:")},
            )
        except Exception as error:
            if getattr(error, "response", {}).get("Error", {}).get("Code") not in {"PreconditionFailed", "412"}:
                raise
            if self.get(scope, artifact) != content:
                raise conflict() from error

    def get(self, scope, artifact):
        try:
            result = self.client.get_object(Bucket=self.bucket, Key=self.key(scope, artifact))
        except Exception as error:
            if getattr(error, "response", {}).get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
                raise HTTPException(404, "Artifact is unavailable.") from error
            raise
        if result.get("ContentLength") != artifact.size_bytes:
            raise HTTPException(409, "Artifact size differs from its inventory.")
        content = result["Body"].read(artifact.size_bytes + 1)
        verify_artifact(artifact, content)
        return content


class ScopedCursor:
    """MAC covers source scope, kind/filter and expiry; no provider key disclosure."""

    def __init__(self, key: bytes):
        if len(key) < 32:
            raise ValueError("Cursor signing key needs at least 32 bytes")
        self.key = key

    def encode(self, *, scope, kind, filter_digest, after):
        data = canonical_bytes(dict(schema=1, scope=scope, kind=kind, filter=filter_digest,
                                    after=after, expiry=(datetime.now(UTC) + timedelta(minutes=15)).timestamp()))
        return base64.urlsafe_b64encode(data + hmac.digest(self.key, data, "sha256")).decode()

    def decode(self, token, *, scope, kind, filter_digest):
        try:
            if len(token) > 4096:
                raise ValueError("Cursor too large")
            raw = base64.b64decode(token, altchars=b"-_", validate=True)
            data, signature = raw[:-32], raw[-32:]
            if not hmac.compare_digest(signature, hmac.digest(self.key, data, "sha256")):
                raise ValueError("Bad signature")
            value = json.loads(data)
            if (value["schema"] != 1 or value["scope"] != scope or value["kind"] != kind
                    or value["filter"] != filter_digest or value["expiry"] <= datetime.now(UTC).timestamp()):
                raise ValueError("Expired or mismatched cursor")
            return value["after"]
        except (ValueError, KeyError, TypeError) as error:
            raise HTTPException(422, "Cursor is invalid for this authorized query.") from error


def repository_from_environment():
    table = os.getenv("AIGP_CONSOLE_ONBOARDING_TABLE") or os.getenv("AIGP_CONSOLE_STATE_TABLE")
    if not table:
        return MemoryOnboardingRepository()
    bucket = os.getenv("AIGP_CONSOLE_ONBOARDING_ARTIFACT_BUCKET")
    artifacts = S3OnboardingArtifactStore(bucket) if bucket else None
    return DynamoOnboardingRepository(table, region_name=os.getenv("AWS_REGION"), artifact_store=artifacts)
