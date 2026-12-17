"""Application-scoped DynamoDB exact-run store, supplied by the adopting host.

The caller owns encryption, IAM, backup and lifecycle for the pk/sk table. This
adapter neither creates resources nor shares a global business-record store.
"""
from __future__ import annotations

import asyncio
import hashlib
import json

from agentic_harness.execution.durable.temporal.attachments import (
    TemporalAttachmentConflict,
    TemporalExactRunBinding,
    TemporalStartIntent,
    validate_exact_binding,
    validate_start_identity,
)


class DynamoTemporalStartStore:
    def __init__(self, client, *, table_name, platform_application_ref, environment):
        if not table_name or not platform_application_ref or not environment:
            raise ValueError("table and exact application/environment are required")
        self.client = client
        self.table = table_name
        self.app = platform_application_ref
        self.environment = environment
        scope = hashlib.sha256(json.dumps([self.app, self.environment], separators=(",", ":")).encode()).hexdigest()
        self.partition = "AIGP-TEMPORAL-START#" + scope

    def _scope(self, record):
        if (record.platform_application_ref, record.environment) != (self.app, self.environment):
            raise TemporalAttachmentConflict("START_STORE_SCOPE_MISMATCH")

    def _key(self, sort):
        return {"pk": {"S": self.partition}, "sk": {"S": sort}}

    @staticmethod
    def _execution_key(intent):
        return hashlib.sha256(intent.execution_ref.encode()).hexdigest()

    async def _get(self, sort, model=None):
        result = await asyncio.to_thread(self.client.get_item, TableName=self.table, Key=self._key(sort), ConsistentRead=True)
        item = result.get("Item")
        if not item:
            return None
        return model.model_validate_json(item["document"]["S"]) if model else json.loads(item["document"]["S"])

    def _put(self, sort, value, *, revision=None):
        document = value.model_dump_json() if hasattr(value, "model_dump_json") else json.dumps(value, sort_keys=True)
        request = {"TableName": self.table, "Item": {**self._key(sort), "document": {"S": document},
                    "revision": {"N": str(getattr(value, "revision", 1))}},
                   "ConditionExpression": "attribute_not_exists(pk)"}
        if revision is not None:
            request.update(ConditionExpression="#revision = :expected", ExpressionAttributeNames={"#revision": "revision"},
                           ExpressionAttributeValues={":expected": {"N": str(revision)}})
        return {"Put": request}

    async def _write(self, writes):
        try:
            await asyncio.to_thread(self.client.transact_write_items, TransactItems=writes)
        except Exception as error:
            response = getattr(error, "response", {})
            code = response.get("Error", {}).get("Code")
            conditional = code == "ConditionalCheckFailedException" or (
                code == "TransactionCanceledException" and
                any(reason.get("Code") == "ConditionalCheckFailed" for reason in response.get("CancellationReasons", [])))
            if conditional:
                raise TemporalAttachmentConflict("START_STORE_REVISION_CONFLICT") from None
            raise

    async def reserve(self, intent):
        self._scope(intent)
        if intent.state != "prepared" or intent.revision != 1:
            raise TemporalAttachmentConflict("INITIAL_START_INTENT_INVALID")
        fence_key = "EXECUTION#" + self._execution_key(intent)
        existing = await self._get(fence_key)
        if existing is not None:
            value = await self._get("INTENT#" + existing["intent_ref"], TemporalStartIntent)
            if value is None:
                raise TemporalAttachmentConflict("START_FENCE_INCONSISTENT")
            self._scope(value)
            validate_start_identity(value, intent)
            return value
        try:
            await self._write([self._put(fence_key, {"intent_ref": intent.intent_ref}),
                               self._put("INTENT#" + intent.intent_ref, intent)])
            return intent.detached()
        except TemporalAttachmentConflict:
            existing = await self._get(fence_key)
            if existing is None:
                raise
            value = await self._get("INTENT#" + existing["intent_ref"], TemporalStartIntent)
            if value is None:
                raise TemporalAttachmentConflict("START_FENCE_INCONSISTENT") from None
            self._scope(value)
            validate_start_identity(value, intent)
            return value

    async def binding(self, intent):
        self._scope(intent)
        value = await self._get("BINDING#" + self._execution_key(intent), TemporalExactRunBinding)
        if value is not None:
            self._scope(value)
            validate_exact_binding(intent, value)
        return value

    async def transition(self, intent, state):
        self._scope(intent)
        allowed = {"prepared": {"dispatch_recorded", "blocked"},
                   "dispatch_recorded": {"uncertain", "blocked"},
                   "uncertain": {"blocked"}, "run_registered": set(), "blocked": set()}
        if state not in allowed[intent.state]:
            raise TemporalAttachmentConflict("START_STATE_TRANSITION_DENIED")
        value = TemporalStartIntent.model_validate({**intent.model_dump(mode="json"),
                                                    "state": state, "revision": intent.revision + 1})
        await self._write([self._put("INTENT#" + intent.intent_ref, value, revision=intent.revision)])
        return value

    async def register(self, intent, binding):
        self._scope(intent)
        self._scope(binding)
        validate_exact_binding(intent, binding)
        old = await self.binding(intent)
        if old is not None:
            if old.run_id != binding.run_id:
                raise TemporalAttachmentConflict("DIFFERENT_NATIVE_RUN_ALREADY_REGISTERED")
            return old
        if intent.state not in {"dispatch_recorded", "uncertain"}:
            raise TemporalAttachmentConflict("START_REGISTRATION_STATE_DENIED")
        value = TemporalStartIntent.model_validate({**intent.model_dump(mode="json"),
                                                    "state": "run_registered", "revision": intent.revision + 1})
        try:
            await self._write([self._put("BINDING#" + self._execution_key(intent), binding),
                               self._put("INTENT#" + intent.intent_ref, value, revision=intent.revision)])
            return binding.detached()
        except TemporalAttachmentConflict:
            old = await self.binding(intent)
            if old is not None and old.run_id == binding.run_id:
                return old
            raise


__all__ = ["DynamoTemporalStartStore"]
