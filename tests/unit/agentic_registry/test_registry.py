"""Unit tests for the reusable agentic_harness.control_plane.registry library (no AWS)."""

import json

from agentic_harness.control_plane.registry import (
    Registry,
    RegistryRecord,
    RegistryRecordKind,
    RuntimeResolver,
)
from agentic_harness.control_plane.registry.agentcore import AgentCoreRegistryAdapter
from agentic_harness_testing.aws_shapes import shaped


class TestCatalog:
    def test_register_get_list_filter(self):
        reg = Registry()
        reg.register(
            RegistryRecord(
                kind=RegistryRecordKind.GUARDRAIL,
                name="pii",
                ref="guardrail:pii",
                attributes={"plane": "code"},
            )
        )
        reg.register(
            RegistryRecord(kind=RegistryRecordKind.AGENT, name="supervisor", ref="arn:sup")
        )
        assert len(reg) == 2
        assert reg.get(RegistryRecordKind.GUARDRAIL, "pii").ref == "guardrail:pii"
        assert reg.get("guardrail", "pii") is not None  # str kind works
        assert reg.names(RegistryRecordKind.AGENT) == ["supervisor"]
        assert reg.filter(RegistryRecordKind.GUARDRAIL, plane="code")[0].name == "pii"
        assert reg.filter(RegistryRecordKind.GUARDRAIL, plane="llm") == []

    def test_replace_and_duplicate_guard(self):
        reg = Registry()
        rec = RegistryRecord(kind=RegistryRecordKind.TOOL, name="t", ref="a")
        reg.register(rec)
        reg.register(RegistryRecord(kind=RegistryRecordKind.TOOL, name="t", ref="b"))
        assert reg.get(RegistryRecordKind.TOOL, "t").ref == "b"  # replaced
        try:
            reg.register(RegistryRecord(kind=RegistryRecordKind.TOOL, name="t"), replace=False)
            raise AssertionError("expected KeyError")
        except KeyError:
            pass

    def test_records_are_immutable(self):
        rec = RegistryRecord(kind=RegistryRecordKind.PROMPT, name="p", ref="prompt:p/v1")
        try:
            rec.name = "other"  # type: ignore[misc]
            raise AssertionError("expected frozen record")
        except Exception:  # pydantic raises ValidationError/TypeError on frozen set
            pass


class TestAgentCoreAdapterParsing:
    """GA data-plane parsing and best-effort discovery behavior."""

    def test_arn_from_search_response_prefers_metadata_then_card(self):
        A = AgentCoreRegistryAdapter
        assert A._arn_from_search_response(
            {"records": [{"metadata": {"runtimeArn": "arn:m"}}]}
        ) == ("arn:m")
        assert A._arn_from_search_response({"records": []}) is None

    def test_target_from_search_response_returns_name_and_arn(self):
        A = AgentCoreRegistryAdapter
        card = {
            "name": "agent-data-extractor",
            "url": "https://gateway.example.com/data-extractor/invocations",
            "skills": [{"id": "extract", "tags": ["runtime:arn:app_data_extractor"]}],
        }
        resp = {
            "discoverableRegistryRecords": [
                {"descriptors": {"a2aAgentCard": {"data": json.dumps(card)}}}
            ]
        }
        assert A._target_from_search_response(resp) == (
            "data-extractor",
            "arn:app_data_extractor",
        )
        assert A._target_from_search_response({"records": []}) is None

    def test_target_from_search_response_falls_back_to_card_name(self):
        card = {
            "name": "data-extractor",
            "skills": [{"id": "extract", "tags": ["runtime:arn:app_data_extractor"]}],
        }
        response = {"records": [{"descriptors": {"a2aAgentCard": {"data": json.dumps(card)}}}]}

        assert AgentCoreRegistryAdapter._target_from_search_response(response) == (
            "data-extractor",
            "arn:app_data_extractor",
        )

    def test_search_runtime_arn_delegates_and_parses(self):
        card = {"skills": [{"id": "x", "tags": ["role:specialist", "runtime:arn:top"]}]}
        resp = {
            "discoverableRegistryRecords": [
                {"descriptors": {"a2aAgentCard": {"data": json.dumps(card)}}}
            ]
        }
        adapter = AgentCoreRegistryAdapter("reg", "us-east-1")

        captured = {}

        @shaped("agent-registry")
        class _FakeClient:
            def search_discoverable_registry_records(self, **kwargs):
                captured.update(kwargs)
                return resp

        adapter._search_client = lambda: (_FakeClient(), "search_discoverable_registry_records")  # type: ignore[method-assign]
        arn = adapter.search_runtime_arn("extract data", filters={"role": {"$ne": "orchestrator"}})
        assert arn == "arn:top"
        assert captured["registryIds"] == ["reg"]
        assert captured["searchQuery"] == "extract data"
        assert "filters" not in captured

    def test_search_sends_only_service_supported_filters(self):
        adapter = AgentCoreRegistryAdapter("reg", "us-east-1")
        captured = {}

        @shaped("agent-registry")
        class _FakeClient:
            def search_discoverable_registry_records(self, **kwargs):
                captured.update(kwargs)
                return {"records": []}

        adapter._search_client = lambda: (_FakeClient(), "search_discoverable_registry_records")  # type: ignore[method-assign]
        adapter.search_runtime_arn(
            "extract data",
            filters={
                "recordType": {"$eq": "AGENT"},
                "role": {"$ne": "orchestrator"},
            },
        )
        assert captured["filters"] == {"recordType": {"$eq": "AGENT"}}

    def test_search_filters_on_any_custom_metadata_field_client_side(self):
        records = [{"name": "a", "customMetadata": {"risk_tier": "high", "owner": "team-x"}},
                   {"name": "b", "customMetadata": {"risk_tier": "low", "owner": "team-x"}},
                   {"name": "c"}]

        @shaped("agent-registry")
        class _FakeClient:
            def search_discoverable_registry_records(self, **kwargs):
                return {"records": records}

        adapter = AgentCoreRegistryAdapter("reg", "us-east-1")
        adapter._search_client = lambda: (_FakeClient(), "search_discoverable_registry_records")  # type: ignore[method-assign]
        found = adapter.search("tools", filters={"risk_tier": "high", "owner": {"$in": ["team-x"]}})
        assert [item["name"] for item in found] == ["a"]
        assert [item["name"] for item in adapter.search("tools", filters={"risk_tier": {"$ne": "high"}})] == ["b", "c"]

    def test_search_excludes_role_client_side(self):
        orchestrator = {
            "name": "supervisor",
            "skills": [
                {
                    "id": "orchestration",
                    "tags": ["role:orchestrator", "runtime:arn:supervisor"],
                }
            ],
        }
        specialist = {
            "name": "data-extractor",
            "skills": [
                {
                    "id": "extract",
                    "tags": ["role:specialist", "runtime:arn:data-extractor"],
                }
            ],
        }
        response = {
            "records": [
                {"descriptors": {"a2aAgentCard": {"data": orchestrator}}},
                {"descriptors": {"a2aAgentCard": {"data": specialist}}},
            ]
        }
        adapter = AgentCoreRegistryAdapter("reg", "us-east-1")
        adapter._search_client = lambda: (  # type: ignore[method-assign]
            type(
                "_FakeClient",
                (),
                {"search_discoverable_registry_records": lambda self, **kwargs: response},
            )(),
            "search_discoverable_registry_records",
        )

        assert adapter.search_target(
            "extract data",
            filters={"role": {"$ne": "orchestrator"}},
        ) == ("data-extractor", "arn:data-extractor")

    def test_resolve_runtime_arn_degrades_on_error(self):
        # No credentials / client error -> None (best-effort), never raises.
        adapter = AgentCoreRegistryAdapter("reg", "us-east-1")

        def _boom():
            raise RuntimeError("no creds")

        adapter._control_client = _boom  # type: ignore[method-assign]
        assert adapter.resolve_runtime_arn("supervisor") is None

    def test_resolve_by_name_lists_for_opaque_id_then_gets_full_record(self):
        calls = []
        card = {
            "name": "specialist",
            "skills": [{"tags": ["runtime:arn:runtime"]}],
        }

        @shaped("agent-registry-control")
        class _Client:
            def can_paginate(self, operation):
                return False

            def list_registry_records(self, **kwargs):
                calls.append(("list", kwargs))
                return {"registryRecords": [{"name": "specialist", "recordId": "opaque-id"}]}

            def get_registry_record(self, **kwargs):
                calls.append(("get", kwargs))
                return {
                    "registryRecord": {"descriptors": {"a2aAgentCard": {"data": json.dumps(card)}}}
                }

        adapter = AgentCoreRegistryAdapter(
            "registry",
            "us-east-1",
            client_factory=lambda service, region: _Client(),
        )
        assert adapter.resolve_runtime_arn("specialist") == "arn:runtime"
        assert calls == [
            (
                "list",
                {
                    "registryId": "registry",
                    "filters": [{"name": "name", "values": ["specialist"]}],
                },
            ),
            (
                "get",
                {"registryId": "registry", "recordId": "opaque-id"},
            ),
        ]

    def test_browse_and_batch_get_use_injected_ga_data_client(self):
        calls = []

        @shaped("agent-registry")
        class _Client:
            def can_paginate(self, operation):
                return False

            def list_discoverable_registry_records(self, **kwargs):
                calls.append(("list", kwargs))
                return {"items": [{"recordId": "a"}]}

            def batch_get_discoverable_registry_record(self, **kwargs):
                calls.append(("batch", kwargs))
                return {"items": [{"recordId": "a"}]}

        adapter = AgentCoreRegistryAdapter(
            "registry",
            "us-east-1",
            client_factory=lambda service, region: _Client(),
        )
        assert adapter.browse(record_types=("AGENT",)) == [{"recordId": "a"}]
        assert adapter.batch_get(("a",)) == [{"recordId": "a"}]
        assert calls[0][1]["filters"] == [{"name": "recordType", "values": ["AGENT"]}]
        assert calls[1][1]["entries"] == [{"registryId": "registry", "recordIds": ["a"]}]

    def test_zero_ttl_disables_adapter_memoization(self):
        calls = {"count": 0}
        response = {
            "items": [
                {
                    "metadata": {"runtimeArn": "arn:runtime"},
                }
            ]
        }

        @shaped("agent-registry")
        class _Client:
            def search_discoverable_registry_records(self, **kwargs):
                calls["count"] += 1
                return response

        adapter = AgentCoreRegistryAdapter(
            "registry",
            "us-east-1",
            cache_ttl_seconds=0,
        )
        adapter._search_client = lambda: (_Client(), "search_discoverable_registry_records")  # type: ignore[method-assign]
        assert adapter.search_runtime_arn("work") == "arn:runtime"
        assert adapter.search_runtime_arn("work") == "arn:runtime"
        assert calls["count"] == 2


class TestRuntimeResolver:
    def test_config_fallback_when_discovery_off(self):
        resolver = RuntimeResolver(config_arns={"supervisor": "arn:cfg"})
        assert resolver.resolve_runtime_arn("supervisor") == "arn:cfg"
        assert resolver.resolve_runtime_arn("missing") is None

    def test_catalog_beats_config(self):
        catalog = Registry(
            [RegistryRecord(kind=RegistryRecordKind.RUNTIME, name="supervisor", ref="arn:cat")]
        )
        resolver = RuntimeResolver(catalog=catalog, config_arns={"supervisor": "arn:cfg"})
        assert resolver.resolve_runtime_arn("supervisor") == "arn:cat"

    def test_capability_gated_off(self):
        resolver = RuntimeResolver(discovery_enabled=False, capability_enabled=True)
        assert resolver.resolve_by_capability("x") is None
