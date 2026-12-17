import re

from aigp_console_api.wire_contract import render_types, type_name


def test_illegal_generic_component_names_have_valid_collision_resistant_references():
    names = ["Observed_Annotated_str_pattern_A-Za-z0-9_", "Observed_Annotated_str_pattern_A_Za-z0-9_", "1.typed"]
    assert len(set(map(type_name, names))) == 3
    assert all(re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", type_name(name)) for name in names)
    document = {"components": {"schemas": {
        names[0]: {"type": "object", "properties": {"value": {"type": "string"}}},
        "Response": {"type": "object", "properties": {"observation": {"$ref": "#/components/schemas/" + names[0]}}},
    }}}
    rendered = render_types(document)
    assert f"export type {type_name(names[0])}" in rendered
    assert f'"observation": {type_name(names[0])};' in rendered
    assert type_name("Response") == "Response"


def test_explicit_historical_omission_is_optional_without_weakening_normal_nullable_defaults():
    rendered = render_types({"components": {"schemas": {"EffectRecord": {
        "type": "object", "properties": {
            "terminal_disposition": {"type": "string", "x-omit-if-null": True},
            "postcondition_digest": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        },
    }}}})
    assert '"terminal_disposition"?: string;' in rendered
    assert '"postcondition_digest": string | null;' in rendered
