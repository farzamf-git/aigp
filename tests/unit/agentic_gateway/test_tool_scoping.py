from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from agentic_harness.control_plane.gateway import (
    AgenticGatewayClient,
    ApiGatewayTargetDefinition,
    GatewayAuthorizationError,
    McpTargetDefinition,
    TargetAuthorizationMode,
    TargetIdentityPolicy,
    ToolMetadata,
    ToolScopeLimitError,
    ToolScopePolicy,
    ToolScopeWarning,
    ToolTagMatchMode,
    select_task_scoped_tools,
)
from agentic_harness.control_plane.gateway.mcp import list_tools_sigv4
from agentic_harness.control_plane.gateway.testing import (
    RecordingTransport,
    StaticSigner,
    json_response,
)


@pytest.fixture(autouse=True)
def fixed_mcp_request_id(monkeypatch):
    monkeypatch.setattr(
        "agentic_harness.control_plane.gateway.targets.mcp.client.uuid",
        SimpleNamespace(uuid4=lambda: SimpleNamespace(hex="1")),
    )


def _target(**overrides) -> McpTargetDefinition:
    values = {
        "name": "operations",
        "tool_names": ("lookup", "update", "admin"),
        "tool_metadata": (
            ToolMetadata(
                name="lookup",
                task_tags=("support", "billing"),
                capability_tags=("read",),
            ),
            ToolMetadata(
                name="update",
                task_tags=("support",),
                capability_tags=("write",),
            ),
            ToolMetadata(
                name="admin",
                task_tags=("administration",),
                capability_tags=("write",),
            ),
        ),
        "tool_scope": ToolScopePolicy(),
    }
    values.update(overrides)
    return McpTargetDefinition(**values)


def _tools_response(*names: str):
    return json_response(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "1",
                "result": {"tools": [{"name": name} for name in names]},
            }
        )
    )


def test_metadata_and_policy_are_immutable_and_canonical() -> None:
    metadata = ToolMetadata(
        name="lookup",
        task_tags=(" Billing ", "billing", "Support"),
        capability_tags=("Read",),
    )

    assert metadata.task_tags == ("billing", "support")
    assert metadata.capability_tags == ("read",)
    with pytest.raises(ValidationError):
        metadata.name = "changed"
    with pytest.raises(ValidationError, match="warning_limit"):
        ToolScopePolicy(warning_limit=5, hard_limit=4)


def test_selector_intersects_declaration_tags_and_authorization_deterministically() -> None:
    evidence = []
    seen: list[str] = []

    selected = select_task_scoped_tools(
        _target(),
        (
            "outside___unrelated",
            "outside___lookup",
            "operations___update",
            "operations___lookup",
            "operations___admin",
            "operations___lookup",
        ),
        task_tags=("SUPPORT",),
        capability_tags=("read",),
        authorize=lambda metadata: seen.append(metadata.name) is None,
        evidence_hook=evidence.append,
    )

    assert selected == ("operations___lookup",)
    assert seen == ["lookup"]
    assert evidence[0].candidate_count == 5
    assert evidence[0].declared_count == 3
    assert evidence[0].tag_matched_count == 1
    assert evidence[0].authorized_count == 1
    assert evidence[0].selected_count == 1


def test_selector_never_adds_metadata_or_authorized_tools_missing_from_candidates() -> None:
    selected = select_task_scoped_tools(
        _target(),
        ("operations___lookup",),
        authorize=lambda _metadata: True,
    )

    assert selected == ("operations___lookup",)
    assert "operations___update" not in selected
    assert "operations___admin" not in selected


def test_predicate_denials_and_errors_fail_closed() -> None:
    evidence = []

    def authorize(metadata: ToolMetadata) -> bool:
        if metadata.name == "lookup":
            raise RuntimeError("provider unavailable")
        return False

    selected = select_task_scoped_tools(
        _target(),
        ("operations___lookup", "operations___update"),
        task_tags=("support",),
        authorize=authorize,
        evidence_hook=evidence.append,
    )

    assert selected == ()
    assert evidence[0].authorization_checked_count == 2
    assert evidence[0].authorization_denied_count == 1
    assert evidence[0].authorization_error_count == 1


def test_non_boolean_authorization_result_fails_closed() -> None:
    selected = select_task_scoped_tools(
        _target(),
        ("operations___lookup",),
        authorize=lambda _metadata: "allowed",  # type: ignore[return-value]
    )

    assert selected == ()


def test_all_tag_mode_requires_every_requested_tag() -> None:
    target = _target(
        tool_scope=ToolScopePolicy(
            task_match=ToolTagMatchMode.ALL,
            capability_match=ToolTagMatchMode.ALL,
        )
    )

    assert select_task_scoped_tools(
        target,
        ("operations___lookup",),
        task_tags=("support", "billing"),
        capability_tags=("read",),
        authorize=lambda _metadata: True,
    ) == ("operations___lookup",)
    assert (
        select_task_scoped_tools(
            target,
            ("operations___lookup",),
            task_tags=("support", "origination"),
            authorize=lambda _metadata: True,
        )
        == ()
    )


def test_warning_and_hard_limits_are_enforced_with_content_free_evidence() -> None:
    warning_target = _target(tool_scope=ToolScopePolicy(warning_limit=1, hard_limit=3))
    with pytest.warns(ToolScopeWarning):
        assert select_task_scoped_tools(
            warning_target,
            ("operations___lookup", "operations___update"),
            task_tags=("support",),
            authorize=lambda _metadata: True,
        ) == ("operations___lookup", "operations___update")

    evidence = []
    hard_target = _target(
        tool_scope=ToolScopePolicy(
            warning_limit=1,
            hard_limit=1,
            emit_runtime_warning=False,
        )
    )
    with pytest.raises(ToolScopeLimitError, match="hard exposure limit"):
        select_task_scoped_tools(
            hard_target,
            ("operations___lookup", "operations___update"),
            task_tags=("support",),
            authorize=lambda _metadata: True,
            evidence_hook=evidence.append,
        )

    serialized = evidence[0].model_dump_json()
    assert evidence[0].outcome == "hard_limit_rejected"
    assert evidence[0].authorized_count == 2
    assert evidence[0].selected_count == 0
    assert "lookup" not in serialized
    assert "update" not in serialized
    assert "support" not in serialized


def test_mcp_metadata_cannot_broaden_declared_tool_names() -> None:
    with pytest.raises(ValidationError, match="undeclared tools"):
        McpTargetDefinition(
            name="operations",
            tool_names=("lookup",),
            tool_metadata=(ToolMetadata(name="delete_everything"),),
        )


def test_api_filters_remain_opaque_and_metadata_only_narrows_candidates() -> None:
    filters = ({"filterPath": "/items/*", "methods": ["GET"]},)
    definition = ApiGatewayTargetDefinition(
        name="api",
        rest_api_id="api-id",
        stage="prod",
        tool_filters=filters,
        tool_metadata=(
            ToolMetadata(
                name="get_item",
                task_tags=("support",),
                capability_tags=("read",),
            ),
        ),
        tool_scope=ToolScopePolicy(),
    )

    assert definition.tool_filters == filters
    assert select_task_scoped_tools(
        definition,
        ("api___get_item", "api___delete_item"),
        task_tags=("support",),
        capability_tags=("read",),
        authorize=lambda _metadata: True,
    ) == ("api___get_item",)


def test_list_tools_applies_scope_after_gateway_discovery() -> None:
    evidence = []
    transport = RecordingTransport(
        [
            _tools_response(
                "operations___admin",
                "operations___lookup",
                "outside___unrelated",
            )
        ]
    )
    definition = _target(
        identity=TargetIdentityPolicy(authorization_mode=TargetAuthorizationMode.GATEWAY_ONLY)
    )

    tools = list_tools_sigv4(
        "https://gateway.example/mcp",
        "us-east-1",
        target_definition=definition,
        task_tags=("support",),
        capability_tags=("read",),
        tool_authorizer=lambda _metadata: True,
        tool_selection_evidence_hook=evidence.append,
        signer=StaticSigner(),
        transport=transport,
    )

    assert tools == ["operations___lookup"]
    assert evidence[0].selected_count == 1


def test_scoped_discovery_requires_authorizer_before_network() -> None:
    transport = RecordingTransport([_tools_response("operations___lookup")])
    definition = _target(
        identity=TargetIdentityPolicy(authorization_mode=TargetAuthorizationMode.GATEWAY_ONLY)
    )

    with pytest.raises(GatewayAuthorizationError, match="authorization predicate"):
        list_tools_sigv4(
            "https://gateway.example/mcp",
            "us-east-1",
            target_definition=definition,
            signer=StaticSigner(),
            transport=transport,
        )

    assert transport.requests == []


def test_existing_unscoped_discovery_behavior_is_preserved() -> None:
    transport = RecordingTransport([_tools_response("operations___lookup", "outside___unrelated")])
    definition = McpTargetDefinition(
        name="operations",
        tool_names=("lookup",),
        identity=TargetIdentityPolicy(authorization_mode=TargetAuthorizationMode.GATEWAY_ONLY),
    )

    assert list_tools_sigv4(
        "https://gateway.example/mcp",
        "us-east-1",
        target_definition=definition,
        signer=StaticSigner(),
        transport=transport,
    ) == ["operations___lookup", "outside___unrelated"]


def test_client_passes_scope_to_discovery_before_resolving_tool(monkeypatch) -> None:
    client = AgenticGatewayClient("https://gateway.example/mcp", "us-east-1")
    captured = {}
    definition = _target()

    def list_tools(**kwargs):
        captured.update(kwargs)
        return ["operations___lookup"]

    monkeypatch.setattr(client, "list_tools", list_tools)
    monkeypatch.setattr(
        client,
        "call_tool",
        lambda name, _arguments, **_kwargs: {"name": name},
    )

    result = client.call_discovered_tool(
        "operations___lookup",
        {},
        definition=definition,
        task_tags=("support",),
        capability_tags=("read",),
        tool_authorizer=lambda _metadata: True,
    )

    assert result == {"name": "operations___lookup"}
    assert captured["definition"].name == "gateway-tools"
    assert captured["definition"].identity.action == "tool:list"
    assert captured["definition"].tool_scope == definition.tool_scope
    assert captured["task_tags"] == ("support",)
    assert captured["capability_tags"] == ("read",)
