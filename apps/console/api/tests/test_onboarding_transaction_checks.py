"""Controlled transaction checks; no provider calls or effect execution."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi import HTTPException

from aigp_console_api.onboarding.service import changed, header
from aigp_console_api.onboarding_contracts import OnboardingJob
from aigp_console_api.onboarding_repository import (
    Check,
    DynamoOnboardingRepository,
    MemoryOnboardingRepository,
    Write,
)

SCOPE = "application-environment:transaction-checks"


def record(ref="operation:one", *, state="running"):
    return OnboardingJob(**header(ref, SCOPE, "actor:controlled"),
                         operation_ref="operation:one", state=state)


class NativeClient:
    def __init__(self, failure=None):
        self.calls = []
        self.failure = failure

    def transact_write_items(self, **request):
        self.calls.append(request)
        if self.failure is not None:
            raise self.failure


@pytest.mark.parametrize("revision", [False, True, 0, -1, 1.0, "1"])
def test_check_revision_does_not_coerce_or_accept_invalid_revision(revision):
    with pytest.raises(ValueError):
        Check(SCOPE, "operation", "operation:one", revision)


def test_memory_check_only_leaves_records_unchanged():
    repo = MemoryOnboardingRepository()
    original = record()
    repo.insert(SCOPE, "operation", original.ref, original)
    before = dict(repo.records)
    repo.transaction((Check(SCOPE, "operation", original.ref, original.revision),
                      Check(SCOPE, "effect", "effect:absent")))
    assert repo.records == before


@pytest.mark.parametrize("check", [
    Check(SCOPE, "operation", "operation:one"),
    Check(SCOPE, "operation", "operation:one", 2),
    Check(SCOPE, "effect", "effect:absent", 1),
])
def test_failed_memory_check_cannot_commit_an_earlier_prepared_write(check):
    repo = MemoryOnboardingRepository()
    original = record()
    repo.insert(SCOPE, "operation", original.ref, original)
    before = dict(repo.records)
    with pytest.raises(HTTPException) as error:
        repo.transaction((Write(SCOPE, "event", "event:terminal", record("event:terminal")),
                          check))
    assert error.value.status_code == 409
    assert repo.records == before


@pytest.mark.parametrize("first", ["retire", "dispatch"])
def test_intent_and_terminalization_cannot_both_win_in_either_order(first):
    repo = MemoryOnboardingRepository()
    operation = record()
    effect = record("effect:one")
    repo.insert(SCOPE, "operation", operation.ref, operation)
    terminal = changed(operation, "actor:controlled", state="failed")
    transactions = {
        "retire": (Write(SCOPE, "operation", operation.ref, terminal, operation.revision),
                   Check(SCOPE, "effect", effect.ref)),
        "dispatch": (Check(SCOPE, "operation", operation.ref, operation.revision),
                     Write(SCOPE, "effect", effect.ref, effect)),
    }
    repo.transaction(transactions[first])
    before_loser = dict(repo.records)
    with pytest.raises(HTTPException) as error:
        repo.transaction(transactions["dispatch" if first == "retire" else "retire"])
    assert error.value.status_code == 409
    assert repo.records == before_loser
    assert (repo.get(SCOPE, "effect", effect.ref, OnboardingJob) is None) == (first == "retire")


def test_concurrent_intent_and_terminalization_have_exactly_one_winner():
    repo = MemoryOnboardingRepository()
    operation, effect = record(), record("effect:one")
    repo.insert(SCOPE, "operation", operation.ref, operation)
    terminal = changed(operation, "actor:controlled", state="failed")
    transactions = (
        (Write(SCOPE, "operation", operation.ref, terminal, operation.revision),
         Check(SCOPE, "effect", effect.ref)),
        (Check(SCOPE, "operation", operation.ref, operation.revision),
         Write(SCOPE, "effect", effect.ref, effect)),
    )
    ready = Barrier(2)

    def attempt(index):
        ready.wait()
        try:
            repo.transaction(transactions[index])
            return index
        except HTTPException as error:
            assert error.status_code == 409
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [index for index in pool.map(attempt, (0, 1)) if index is not None]
    assert len(winners) == 1
    stored = repo.get(SCOPE, "operation", operation.ref, OnboardingJob)
    dispatched = repo.get(SCOPE, "effect", effect.ref, OnboardingJob)
    assert (stored.state == "failed" and dispatched is None) if winners == [0] else (
        stored == operation and dispatched == effect)


def test_dynamo_emits_atomic_revision_absence_and_write_actions():
    client = NativeClient()
    repo = DynamoOnboardingRepository("owned-state", client=client)
    effect = record("effect:one")
    repo.transaction((Check(SCOPE, "operation", "operation:one", 2),
                      Check(SCOPE, "effect", "effect:other"),
                      Write(SCOPE, "effect", effect.ref, effect)))
    assert len(client.calls) == 1
    actions = client.calls[0]["TransactItems"]
    assert actions[0] == {"ConditionCheck": {
        "TableName": "owned-state", "Key": repo.key(SCOPE, "operation", "operation:one"),
        "ConditionExpression": "#revision = :expected",
        "ExpressionAttributeNames": {"#revision": "revision"},
        "ExpressionAttributeValues": {":expected": {"N": "2"}},
    }}
    assert actions[1] == {"ConditionCheck": {
        "TableName": "owned-state", "Key": repo.key(SCOPE, "effect", "effect:other"),
        "ConditionExpression": "attribute_not_exists(pk)",
    }}
    assert actions[2]["Put"]["Item"]["pk"] == repo.key(SCOPE, "effect", effect.ref)["pk"]
    assert actions[2]["Put"]["ConditionExpression"] == "attribute_not_exists(pk)"


@pytest.mark.parametrize("factory", [MemoryOnboardingRepository,
                                   lambda: DynamoOnboardingRepository("owned-state", client=NativeClient())])
@pytest.mark.parametrize("checks_first", [False, True])
def test_duplicate_check_and_write_key_is_rejected_before_mutation(factory, checks_first):
    repo = factory()
    value = record()
    actions = (Check(SCOPE, "operation", value.ref, 1),
               Write(SCOPE, "operation", value.ref, value))
    if not checks_first:
        actions = tuple(reversed(actions))
    with pytest.raises(ValueError):
        repo.transaction(actions)
    if isinstance(repo, MemoryOnboardingRepository):
        assert repo.records == {}
    else:
        assert repo.client.calls == []


def test_duplicate_checks_and_invalid_late_key_never_reach_dynamo():
    client = NativeClient()
    repo = DynamoOnboardingRepository("owned-state", client=client)
    with pytest.raises(ValueError):
        repo.transaction((Check(SCOPE, "effect", "effect:one"),
                          Check(SCOPE, "effect", "effect:one")))
    with pytest.raises(ValueError):
        repo.transaction((Write(SCOPE, "event", "event:one", record("event:one")),
                          Check(SCOPE, "unregistered.kind", "effect:one")))
    assert client.calls == []


@pytest.mark.parametrize("factory", [MemoryOnboardingRepository,
                                   lambda: DynamoOnboardingRepository("owned-state", client=NativeClient())])
def test_action_limit_includes_checks_and_does_not_split_or_truncate(factory):
    repo = factory()
    value = record()
    actions = tuple(Check(SCOPE, "effect", f"effect:{index}") for index in range(99))
    repo.transaction((*actions, Write(SCOPE, "operation", value.ref, value)))
    with pytest.raises(ValueError):
        repo.transaction((*actions, Check(SCOPE, "effect", "effect:100"),
                          Write(SCOPE, "other-operation", value.ref, value)))
    with pytest.raises(ValueError):
        repo.transaction(())
    if isinstance(repo, DynamoOnboardingRepository):
        assert len(repo.client.calls) == 1
        assert len(repo.client.calls[0]["TransactItems"]) == 100
    else:
        assert len(repo.records) == 1


@pytest.mark.parametrize("code,reasons,expected", [
    ("TransactionCanceledException", [{"Code": "ConditionalCheckFailed"}], 409),
    ("TransactionCanceledException", [{"Code": "None"}], 503),
    ("AccessDeniedException", [], 503),
])
def test_native_check_failure_preserves_conflict_or_unknown_outcome(code, reasons, expected):
    class Failure(Exception):
        response = {"Error": {"Code": code}, "CancellationReasons": reasons}

    client = NativeClient(Failure())
    repo = DynamoOnboardingRepository("owned-state", client=client)
    with pytest.raises(HTTPException) as error:
        repo.transaction((Check(SCOPE, "operation", "operation:one", 2),
                          Write(SCOPE, "event", "event:one", record("event:one"))))
    assert error.value.status_code == expected
    assert len(client.calls) == 1
