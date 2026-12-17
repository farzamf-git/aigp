"""CloudFormation refuses null values anywhere in a template; a flow-style YAML comma makes one silently."""

from pathlib import Path

import yaml

KIT = Path(__file__).resolve().parents[1] / "kit"


class _Loader(yaml.SafeLoader):
    pass


def _tag(loader, suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_mapping(node, deep=True)


_Loader.add_multi_constructor("!", _tag)


def _nulls(node, path="$"):
    if node is None:
        yield path
    elif isinstance(node, dict):
        for key, value in node.items():
            yield from _nulls(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _nulls(value, f"{path}[{index}]")


def test_no_kit_template_has_a_null_value():
    found = {path.name: list(_nulls(yaml.load(path.read_text(), Loader=_Loader)))
             for path in sorted(KIT.glob("*.yaml")) if "Resources" in path.read_text()}
    assert {name: nulls for name, nulls in found.items() if nulls} == {}
