"""Gate: no template can replace an AWS::Lambda::Version without changing its function.

Lambda publishes a version only from a changed function (API_PublishVersion), so every input of a version's
replacement properties must also feed the function outside its Tags (resource-requirements/AWS.Lambda.Version.yaml
replacement_coupling). np aigp-np-test-call failed this on 2026-11-11 (AlreadyExists).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SIBLING = ROOT.parent / "onboarding-agent"
TEMPLATES = sorted((ROOT / "apps/console/infra/templates").glob("*.yaml")) + sorted((SIBLING / "kit").glob("**/*.yaml"))


def requirements():
    spec = importlib.util.spec_from_file_location("aigp_resource_requirements",
                                                  ROOT / "apps/console/infra/tools/resource_requirements.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class Loader(yaml.SafeLoader):
    pass


def _intrinsic(loader, suffix, node):
    name = "Ref" if suffix == "Ref" else f"Fn::{suffix}"
    value = (loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode)
             else loader.construct_sequence(node) if isinstance(node, yaml.SequenceNode) else loader.construct_mapping(node))
    return {name: value}


Loader.add_multi_constructor("!", _intrinsic)


def load(path: Path) -> dict:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=Loader) or {}


@pytest.mark.parametrize("path", [path for path in TEMPLATES if "AWS::Lambda::Version" in path.read_text(encoding="utf-8")],
                         ids=lambda path: path.name)
def test_no_version_replacement_without_a_function_change(path):
    assert requirements().replacement_coupling_errors(load(path)) == []


def test_the_rule_catches_the_live_failure():
    template = {"Parameters": {"SourceRevision": {"Type": "String"}}, "Resources": {
        "Function": {"Type": "AWS::Lambda::Function", "Properties": {
            "Description": "fixed", "Tags": [{"Key": "aigp:source-revision", "Value": {"Ref": "SourceRevision"}}]}},
        "Version": {"Type": "AWS::Lambda::Version", "Properties": {
            "FunctionName": {"Ref": "Function"}, "Description": {"Fn::Sub": "test call at ${SourceRevision}"}}}}}
    errors = requirements().replacement_coupling_errors(template)
    assert len(errors) == 1 and "['SourceRevision']" in errors[0]
    template["Resources"]["Function"]["Properties"]["Description"] = {"Fn::Sub": "at ${SourceRevision}"}
    assert requirements().replacement_coupling_errors(template) == []


def test_a_version_of_an_outside_function_fails_closed():
    template = {"Resources": {"Version": {"Type": "AWS::Lambda::Version", "Properties": {"FunctionName": "other"}}}}
    assert "must be a Ref" in requirements().replacement_coupling_errors(template)[0]
