"""Inventory only fixed installed owners; compare supported schema semantics conservatively."""

from __future__ import annotations

import importlib.metadata
import inspect
from pathlib import Path

from aigp_console_api.control_configuration import OWNER_SCHEMAS, owner_model
from aigp_console_api.onboarding.canonical import canonical_bytes, content_digest
from aigp_console_api.onboarding.contract_models import (
    CompatibilityIssue,
    CompatibilityReport,
    SchemaDescriptor,
)


def validate_local_schema(schema: dict, *, maximum_depth: int = 32, maximum_refs: int = 256):
    """Reject external refs, unbounded recursive graphs and excessive schema content."""
    if len(canonical_bytes(schema)) > 1024 * 1024:
        raise ValueError("Schema bundle exceeds the approved limit")
    ref_count = 0
    dialect = schema.get("$schema")
    if dialect is not None and dialect not in {
        "https://json-schema.org/draft/2020-12/schema",
        "https://spec.openapis.org/oas/3.1/dialect/base",
    }:
        raise ValueError("Schema dialect requires an explicitly reviewed adapter")

    def resolve(ref):
        if not ref.startswith("#/"):
            raise ValueError("Only inventory-local JSON schema references are supported")
        target = schema
        for segment in ref[2:].split("/"):
            segment = segment.replace("~1", "/").replace("~0", "~")
            if not isinstance(target, dict) or segment not in target:
                raise ValueError("Unresolved local schema reference")
            target = target[segment]
        return target

    def walk(node, depth, active):
        nonlocal ref_count
        if depth > maximum_depth:
            raise ValueError("Schema exceeds the approved nesting depth")
        if isinstance(node, dict):
            if node is not schema and ("$id" in node or "$schema" in node):
                raise ValueError("Embedded schema resources require a reviewed URI-aware adapter")
            if any(key in node for key in ("$dynamicRef", "$dynamicAnchor", "$anchor", "$recursiveRef", "$recursiveAnchor")):
                raise ValueError("Dynamic or anchored schema references require a reviewed adapter")
            if "$ref" in node:
                if set(node) - {"$ref", "title", "description", "default", "examples"}:
                    raise ValueError("Reference sibling constraints require a reviewed adapter")
                ref_count += 1
                if ref_count > maximum_refs:
                    raise ValueError("Schema exceeds the approved reference count")
                ref = node["$ref"]
                if not isinstance(ref, str) or ref in active:
                    raise ValueError("Recursive schemas require a reviewed bounded adapter")
                walk(resolve(ref), depth + 1, (*active, ref))
            for key, value in node.items():
                if key != "$ref":
                    walk(value, depth + 1, active)
        elif isinstance(node, list):
            for value in node:
                walk(value, depth + 1, active)

    walk(schema, 0, ())


def installed_owner_inventory(*, source_subject_ref: str, revision: int = 1):
    """No client-controlled module/class/file names enter this exporter."""
    result = []
    for owner, (_, module, name, _) in OWNER_SCHEMAS.items():
        distribution = (
            "aigp-agentic-harness-delivery" if module.startswith("agentic_harness_delivery")
            else "aigp-agentic-harness-testing" if module.startswith("agentic_harness_testing")
            else "aigp-agentic-harness"
        )
        version = importlib.metadata.version(distribution)
        model = owner_model(owner)
        schema = model.model_json_schema()
        features = ["local-references", "pydantic-owner-validation"]
        try:
            validate_local_schema(schema)
        except ValueError:
            features.append("bounded-adapter-required")
        imported = __import__(module, fromlist=[name])
        source = inspect.getsourcefile(getattr(imported, name))
        source_path = f"{module.replace('.', '/')}.py:{name}"
        digest = content_digest(schema)
        result.append(SchemaDescriptor(
            schema_ref=f"schema:{owner}@{version}", owner=owner, distribution=distribution,
            version=version, schema_name=name, schema_digest=digest,
            source_subject_ref=source_subject_ref, source_path=source_path,
            schema_artifact_ref=f"artifact:schema-{digest.removeprefix('sha256:')}",
            schema_definition=schema, schema_mode="configuration",
            supported_features=tuple(features), inventory_revision=revision,
            field_classifications={
                "/" + key: "secret_reference" if "secret" in key else "public"
                for key in schema.get("properties", {})
            },
        ))
        if source is None or not Path(source).is_file():
            raise ValueError("Installed owner source provenance is unavailable")
    return tuple(result)


def compare_schemas(old: dict, new: dict, *, direction: str) -> CompatibilityReport:
    """A schema subset check, never a claim about custom validator/business equivalence."""
    if direction not in {"input", "output"}:
        raise ValueError("Compatibility direction must be input or output")
    validate_local_schema(old)
    validate_local_schema(new)
    issues = []
    # For input old producer values must remain accepted by new. For output
    # new producer values must remain accepted by the old consumer.
    source, destination = (old, new) if direction == "input" else (new, old)
    source_root, destination_root = source, destination
    ignored = {"title", "description", "default", "examples", "$defs", "$schema", "$id"}
    supported = {
        "$ref", "type", "properties", "required", "additionalProperties", "enum", "const",
        "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minLength",
        "maxLength", "minItems", "maxItems", "items", "anyOf", "oneOf", "pattern",
        "format", "multipleOf", "uniqueItems",
    }

    def add(path, reason, disposition="breaking"):
        issues.append(CompatibilityIssue(path=path, reason_code=reason, disposition=disposition))

    def deref(node, root):
        while isinstance(node, dict) and "$ref" in node:
            target = root
            for key in node["$ref"][2:].split("/"):
                target = target[key.replace("~1", "/").replace("~0", "~")]
            node = target
        return node

    def visit(a, b, path):
        a, b = deref(a, source_root), deref(b, destination_root)
        if a == b:
            return
        if not isinstance(a, dict) or not isinstance(b, dict):
            if b is not True:
                add(path, "unsupported_schema_form", "unsupported")
            return
        if (set(a) | set(b)) - supported - ignored:
            add(path, "unsupported_schema_keyword", "unsupported")
        for keyword in ("oneOf", "anyOf"):
            if keyword in a or keyword in b:
                if a.get(keyword) != b.get(keyword):
                    add(path + "/" + keyword, "changed_union_requires_consumer_tests", "unsupported")
                return
        at, bt = a.get("type"), b.get("type")
        if bt is not None and at != bt:
            allowed = set(bt if isinstance(bt, list) else [bt])
            actual = set(at if isinstance(at, list) else [at])
            if not actual <= allowed and not (actual == {"integer"} and "number" in allowed):
                add(path + "/type", "accepted_type_narrowed")
        if "enum" in b and ("enum" not in a or not all(x in b["enum"] for x in a["enum"])):
            add(path + "/enum", "accepted_enum_narrowed")
        if "const" in b and a.get("const") != b["const"]:
            add(path + "/const", "accepted_constant_changed")
        for keyword in ("minimum", "exclusiveMinimum", "minLength", "minItems"):
            if keyword in b and (keyword not in a or b[keyword] > a[keyword]):
                add(path + "/" + keyword, "minimum_narrowed")
        for keyword in ("maximum", "exclusiveMaximum", "maxLength", "maxItems"):
            if keyword in b and (keyword not in a or b[keyword] < a[keyword]):
                add(path + "/" + keyword, "maximum_narrowed")
        for keyword in ("pattern", "format", "multipleOf"):
            if keyword in b and a.get(keyword) != b[keyword]:
                add(path + "/" + keyword, "changed_predicate_requires_consumer_tests", "unsupported")
        if b.get("uniqueItems") and not a.get("uniqueItems"):
            add(path + "/uniqueItems", "unique_items_required")
        if set(b.get("required", ())) - set(a.get("required", ())):
            add(path + "/required", "required_field_added")
        ap, bp = a.get("properties", {}), b.get("properties", {})
        if b.get("additionalProperties") is False:
            if a.get("additionalProperties", True) is not False or set(ap) - set(bp):
                add(path + "/additionalProperties", "extra_fields_rejected")
        elif isinstance(b.get("additionalProperties"), dict):
            if not isinstance(a.get("additionalProperties"), dict):
                add(path + "/additionalProperties", "extra_fields_constrained", "unsupported")
            else:
                visit(a["additionalProperties"], b["additionalProperties"], path + "/additionalProperties")
        for key in set(ap) & set(bp):
            visit(ap[key], bp[key], path + "/properties/" + key)
        for key in set(bp) - set(ap):
            if a.get("additionalProperties", True) is not False:
                add(path + "/properties/" + key, "new_field_constrains_prior_extras", "unsupported")
        if "items" in b:
            if "items" not in a:
                add(path + "/items", "items_newly_constrained")
            else:
                visit(a["items"], b["items"], path + "/items")

    visit(source, destination, "")
    status = "breaking" if any(i.disposition == "breaking" for i in issues) else "unsupported" if issues else "compatible"
    return CompatibilityReport(
        old_digest=content_digest(old), new_digest=content_digest(new), direction=direction,
        status=status, issues=tuple(issues),
    )
