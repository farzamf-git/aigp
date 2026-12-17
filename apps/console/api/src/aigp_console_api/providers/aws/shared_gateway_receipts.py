"""Small closed JSON schema dialect and deterministic monetary receipt evaluation."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from aigp_console_api.onboarding.canonical import parse_finite_json

# A model route's request carries retrieved documents, so a string may be long; the bound stays explicit.
MAX_STRING_LENGTH = 100_000


def validate_schema(schema, depth=0):
    if not isinstance(schema, dict) or depth > 8:
        raise ValueError("Approved receipt schema must be a bounded closed object")
    kind = schema.get("type")
    allowed = {"type", "const", "enum"}
    if kind == "object":
        allowed |= {"properties", "required", "additionalProperties"}
        properties = schema.get("properties")
        required = schema.get("required")
        if schema.get("additionalProperties") is not False or not isinstance(properties, dict) \
                or not isinstance(required, list) or set(required) != set(properties) \
                or len(required) != len(set(required)) or len(properties) > 64:
            raise ValueError("Every approved object field must be declared, required and closed")
        for child in properties.values():
            validate_schema(child, depth + 1)
    elif kind == "array":
        # contains/minContains/maxContains (JSON Schema 2020-12): at most N items may be the large kind.
        allowed |= {"items", "maxItems", "minItems", "contains", "minContains", "maxContains"}
        if type(schema.get("maxItems")) is not int or not 0 <= schema["maxItems"] <= 100:
            raise ValueError("Approved arrays require bounded item counts")
        validate_schema(schema.get("items"), depth + 1)
        if "contains" in schema:
            if any(type(schema.get(key, 0)) is not int for key in ("minContains", "maxContains")) \
                    or not 0 <= schema.get("minContains", 1) <= schema.get("maxContains", -1) <= schema["maxItems"]:
                raise ValueError("Approved contains clauses require bounded counts")
            validate_schema(schema["contains"], depth + 1)
        elif {"minContains", "maxContains"} & set(schema):
            raise ValueError("Contains counts need a contains schema")
    elif kind == "integer":
        allowed |= {"minimum", "maximum"}
        if type(schema.get("minimum")) is not int or type(schema.get("maximum")) is not int \
                or not 0 <= schema["minimum"] <= schema["maximum"] <= 1000000:
            raise ValueError("Approved integers require finite nonnegative bounds")
    elif kind == "number":
        allowed |= {"minimum", "maximum"}
        if any(type(schema.get(key)) not in (int, float) for key in ("minimum", "maximum")) \
                or not 0 <= schema["minimum"] <= schema["maximum"] <= 1000000:
            raise ValueError("Approved numbers require finite nonnegative bounds")
    elif kind == "string":
        allowed |= {"maxLength", "minLength"}
        if type(schema.get("maxLength")) is not int or not 1 <= schema["maxLength"] <= MAX_STRING_LENGTH:
            raise ValueError("Approved strings require bounded lengths")
    elif kind != "boolean":
        raise ValueError("Receipt schema type is unsupported")
    if set(schema) - allowed:
        raise ValueError("Approved schema cannot select references, code or unsupported validators")
    # Canonical finite JSON rejects executable/object metadata and nonfinite constants.
    parse_finite_json(json.dumps(schema, allow_nan=False).encode(), maximum_bytes=32768)


def validate_value(value, schema, depth=0):
    if depth > 8:
        raise ValueError("Receipt nesting is unbounded")
    kind = schema["type"]
    if "const" in schema and (type(value) is not type(schema["const"]) or value != schema["const"]):
        raise ValueError("Receipt constant does not match")
    if "enum" in schema and not any(type(value) is type(item) and value == item for item in schema["enum"]):
        raise ValueError("Receipt choice is unapproved")
    if kind == "object":
        if not isinstance(value, dict) or set(value) != set(schema["properties"]):
            raise ValueError("Receipt fields differ from the approved closed contract")
        for key, child in schema["properties"].items():
            validate_value(value[key], child, depth + 1)
    elif kind == "array":
        if not isinstance(value, list) or not schema.get("minItems", 0) <= len(value) <= schema["maxItems"]:
            raise ValueError("Receipt array is unbounded")
        for item in value:
            validate_value(item, schema["items"], depth + 1)
        if "contains" in schema:
            matches = sum(_matches(item, schema["contains"], depth + 1) for item in value)
            if not schema.get("minContains", 1) <= matches <= schema["maxContains"]:
                raise ValueError("Receipt array holds too many or too few of a bounded kind")
    elif kind == "integer":
        if type(value) is not int or not schema["minimum"] <= value <= schema["maximum"]:
            raise ValueError("Receipt quantity is outside the approved bounds")
    elif kind == "string":
        if not isinstance(value, str) or not schema.get("minLength", 0) <= len(value) <= schema["maxLength"]:
            raise ValueError("Receipt string is outside the approved bounds")
    elif kind == "number":
        if type(value) not in (int, float) or not schema["minimum"] <= value <= schema["maximum"]:
            raise ValueError("Receipt number is outside the approved bounds")
    elif type(value) is not bool:
        raise ValueError("Receipt boolean must be exact")


def _matches(value, schema, depth):
    try:
        validate_value(value, schema, depth)
    except ValueError:
        return False
    return True


def pointer(value, path):
    for part in path.split("/")[1:]:
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(value, dict) or part not in value:
            raise ValueError("Approved usage receipt is missing")
        value = value[part]
    return value


def actual_amount(component, result):
    if component.kind == "gateway":
        return component.unit_price_usd
    receipt = pointer(result, component.receipt_pointer)
    validate_value(receipt, component.receipt_schema)
    quantity = 1
    for factor in component.factors:
        value = pointer(result, factor.pointer)
        if type(value) is not int or not factor.minimum <= value <= factor.maximum:
            raise ValueError("Reported usage exceeds the approved paid dispatch envelope")
        quantity *= value
    reported = pointer(result, component.amount_pointer)
    if not isinstance(reported, str) or len(reported) > 64:
        raise ValueError("Receipt amount must be an exact finite decimal string")
    try:
        amount = Decimal(reported)
    except InvalidOperation:
        raise ValueError("Receipt amount is not a decimal") from None
    expected = component.unit_price_usd * quantity
    if not amount.is_finite() or amount != expected or amount > component.maximum_amount:
        raise ValueError("Receipt amount differs from its pinned price and measured quantities")
    return amount
