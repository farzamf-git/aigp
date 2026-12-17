"""Transport-only client: explicit scopes, exact envelopes, no credential/retry policy."""

import pytest

from agentic_harness.shared.config.canonical import canonical_bytes, parse_finite_json
from agentic_harness_delivery.onboarding import (
    OnboardingApiError,
    OnboardingClient,
    OnboardingHttpResponse,
    OnboardingMutation,
)


class Transport:
    def __init__(self, status=200, result=None):
        self.requests = []
        self.status, self.result = status, result or {"ref": "draft:sample", "revision": 1}

    def request(self, **request):
        self.requests.append(request)
        return OnboardingHttpResponse(self.status, canonical_bytes(self.result), {})


def test_exact_envelope_cas_and_stable_mutation_key():
    transport = Transport()
    scope = OnboardingClient(transport).scope(application_ref="application:sample", environment="environment:test")
    scope.mutate(OnboardingMutation.UPDATE_DRAFT, {"system_manifest_ref": "system:approved"},
                 idempotency_key="same-command-key", expected_revision=4, ref="draft:sample")
    request = transport.requests[0]
    assert request["method"] == "PATCH"
    assert request["path"] == "/v1/onboarding/applications/application%3Asample/environments/environment%3Atest/drafts/draft%3Asample"
    assert request["headers"]["Idempotency-Key"] == "same-command-key"
    assert parse_finite_json(request["body"]) == {
        "schema_version": "aigp.onboarding.v1", "expected_revision": 4, "subject_ref": "draft:sample",
        "payload": {"system_manifest_ref": "system:approved"},
    }


@pytest.mark.parametrize("application,environment", [
    ("sample", "environment:test"), ("application:sample", "test"),
    ("application:sample/other", "environment:test"), ("application:sample%2Fother", "environment:test"),
    ("application:", "environment:test"), ("application:sample", "environment:"),
    ("application:sample name", "environment:test"), ("application:sample\x7f", "environment:test"),
])
def test_no_implicit_environment_alias_or_path_escape(application, environment):
    with pytest.raises(ValueError):
        OnboardingClient(Transport()).scope(application_ref=application, environment=environment)


def test_no_mutation_retry_or_payload_leak_on_provider_failure():
    transport = Transport(503, {"detail": {"code": "adapter_unconfigured", "message": "payload: private"}})
    scope = OnboardingClient(transport).scope(application_ref="application:sample", environment="environment:test")
    with pytest.raises(OnboardingApiError) as captured:
        scope.mutate(OnboardingMutation.CREATE_DRAFT, {"source": "private"}, idempotency_key="command", expected_revision=0)
    assert captured.value.code == "adapter_unconfigured" and captured.value.retriable
    assert "private" not in str(captured.value) and len(transport.requests) == 1


def test_pagination_and_operation_handle_remain_explicit():
    transport = Transport(result={"items": [{"ref": "draft:sample"}], "next_cursor": "opaque+next"})
    scope = OnboardingClient(transport).scope(application_ref="application:sample", environment="environment:test")
    page = scope.page("drafts", limit=5, cursor="opaque cursor")
    assert page.next_cursor == "opaque+next" and len(page.items) == 1
    assert "limit=5&cursor=opaque+cursor" in transport.requests[0]["path"]
    handle = scope.operation_handle({"operation": {"ref": "operation:sample", "revision": 2, "state": "reconciliation_required"}})
    assert handle.scope == scope.scope and handle.state == "reconciliation_required"
    with pytest.raises(ValueError):
        scope.page("drafts", limit=101)
    with pytest.raises(ValueError):
        scope.mutate(OnboardingMutation.UPDATE_DRAFT, {}, expected_revision=1, idempotency_key="command",
                     ref="draft:sample", subject_ref="draft:other")


@pytest.mark.parametrize("key", ["bad\x7f", "non-ascii-é", "bad\n"])
def test_idempotency_key_matches_server_ascii_contract(key):
    scope = OnboardingClient(Transport()).scope(application_ref="application:sample", environment="environment:test")
    with pytest.raises(ValueError):
        scope.mutate(OnboardingMutation.CREATE_DRAFT, {}, expected_revision=0, idempotency_key=key)


def test_plan_path_and_reviewed_status_cas_subject_are_distinct():
    transport = Transport()
    scope = OnboardingClient(transport).scope(application_ref="application:sample", environment="environment:test")
    with pytest.raises(ValueError, match="status subject"):
        scope.mutate(OnboardingMutation.APPROVE_PLAN, {}, expected_revision=2, idempotency_key="approval", ref="plan:sample")
    scope.mutate(OnboardingMutation.APPROVE_PLAN, {"decision": "approve"}, expected_revision=2,
                 idempotency_key="approval", ref="plan:sample", subject_ref="plan-status:plan:sample")
    assert transport.requests[0]["path"].endswith("/plans/plan%3Asample/approval")
    assert parse_finite_json(transport.requests[0]["body"])["subject_ref"] == "plan-status:plan:sample"


@pytest.mark.parametrize("revision", [True, 0, -1, 1.5, "1", None])
def test_operation_handle_requires_exact_positive_integer_revision(revision):
    scope = OnboardingClient(Transport()).scope(application_ref="application:sample", environment="environment:test")
    with pytest.raises(ValueError, match="positive revision"):
        scope.operation_handle({"ref": "operation:sample", "revision": revision, "state": "running"})


@pytest.mark.parametrize("result", [
    {"items": [], "next_cursor": "x" * 8193},
    {"items": [{"ref": "first"}, {"ref": "second"}], "next_cursor": None},
])
def test_pagination_bounds_returned_cursor_and_item_count(result):
    scope = OnboardingClient(Transport(result=result)).scope(application_ref="application:sample", environment="environment:test")
    with pytest.raises(ValueError, match="cursor is malformed|item limit"):
        scope.page("drafts", limit=1)
