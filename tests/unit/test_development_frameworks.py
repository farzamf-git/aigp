"""Real optional framework APIs over a controlled, admitted boundary.

These checks prove the documented synchronous adapter seams only. The policy,
identity, routes, budget and telemetry provider outcomes are controlled fixtures,
not native-provider certification.
"""
from __future__ import annotations

import importlib
import importlib.util
import sys

import pytest
from pydantic import ValidationError

from agentic_harness_delivery.development.generator import APP_SOURCE, adapter_source


def installed(framework):
    package = {"sdk_callable": None, "strands_tools": "strands", "langgraph_node": "langgraph"}[framework]
    if package and importlib.util.find_spec(package) is None:
        pytest.skip(f"Optional {package} conformance dependency is not installed; run the pinned conformance command")


def load(framework, tmp_path, monkeypatch):
    installed(framework)
    (tmp_path / "application.py").write_text(APP_SOURCE)
    (tmp_path / "adapter.py").write_text(adapter_source(framework))
    monkeypatch.syspath_prepend(str(tmp_path))
    # Separate application-owned composition roots for each fixture.
    for key in ("application", "adapter"):
        sys.modules.pop(key, None)
    importlib.invalidate_caches()
    application = importlib.import_module("application")
    adapter = importlib.import_module("adapter")
    return application, adapter


class ControlledBoundary:
    def __init__(self, result_model):
        self.result_model = result_model
        self.authority = True
        self.route = True
        self.budget = True
        self.observed = []
        self.settled = set()
        self.reservations = 0

    def __call__(self, request):
        if not self.authority:
            raise PermissionError("Current user/workload/delegation authority denied")
        self.observed.extend(("identity:user", "identity:workload", "identity:delegated", "authorization:current", "contracts:request"))
        if not self.route:
            raise PermissionError("Unapproved direct model/tool route denied")
        self.observed.append("routes:approved")
        if not self.budget:
            raise PermissionError("FinOps reservation denied")
        if request.request_ref not in self.settled:
            self.reservations += 1
            self.observed.extend(("budget:reserve", "budget:settle", "telemetry:content-safe", "evaluation:required", "hitl:available"))
            self.settled.add(request.request_ref)
        return self.result_model(request_ref=request.request_ref, outcome="controlled")


def invoke(framework, wired, ref="request:controlled"):
    if framework == "strands_tools":
        return wired(request_ref=ref)
    return wired.invoke({"request_ref": ref, "outcome": ""}) if framework == "langgraph_node" else wired({"request_ref": ref})


@pytest.mark.parametrize("framework", ["sdk_callable", "strands_tools", "langgraph_node"])
def test_supported_real_adapters_cross_controlled_governed_seam_and_denials(framework, tmp_path, monkeypatch):
    application, adapter = load(framework, tmp_path, monkeypatch)
    boundary = ControlledBoundary(application.Result)
    wired = adapter.wire(boundary)
    assert invoke(framework, wired)["outcome"] == "controlled"
    expected = {"identity:user", "identity:workload", "identity:delegated", "authorization:current",
                "contracts:request", "routes:approved", "budget:reserve", "budget:settle",
                "telemetry:content-safe", "evaluation:required", "hitl:available"}
    assert expected.issubset(boundary.observed)
    invoke(framework, wired)
    assert boundary.reservations == 1
    boundary.authority = False
    with pytest.raises(PermissionError):
        invoke(framework, wired, "request:denied")
    boundary.authority, boundary.route = True, False
    with pytest.raises(PermissionError):
        invoke(framework, wired, "request:direct-model")
    boundary.route, boundary.budget = True, False
    with pytest.raises(PermissionError):
        invoke(framework, wired, "request:no-budget")
    assert boundary.reservations == 1


@pytest.mark.parametrize("framework", ["sdk_callable", "strands_tools", "langgraph_node"])
def test_real_adapters_validate_output_before_emitting_it(framework, tmp_path, monkeypatch):
    _application, adapter = load(framework, tmp_path, monkeypatch)
    wired = adapter.wire(lambda request: {"request_ref": request.request_ref, "outcome": {"secret": "must-not-emit"}})
    with pytest.raises(ValidationError):
        invoke(framework, wired)


def test_callable_contract_failure_precedes_any_effect(tmp_path, monkeypatch):
    _application, adapter = load("sdk_callable", tmp_path, monkeypatch)
    calls = []
    wired = adapter.wire(lambda request: calls.append(request))
    with pytest.raises(ValidationError):
        wired({"request_ref": "request:controlled", "unapproved": True})
    assert calls == []
