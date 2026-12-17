"""Presence-aware owner rule evaluation. Unreviewed fields never become overrides."""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation

from aigp_console_api.onboarding.canonical import canonical_bytes
from aigp_console_api.onboarding.configuration_models import FieldProvenance, OwnerRuleSet

ABSENT = object()


def pointer_get(value, pointer, default=ABSENT):
    current = value
    for key in pointer.lstrip("/").split("/"):
        key = key.replace("~1", "/").replace("~0", "~")
        if not isinstance(current, dict) or key not in current:
            return default
        current = current[key]
    return current


def pointer_set(value, pointer, item):
    keys = [key.replace("~1", "/").replace("~0", "~") for key in pointer.lstrip("/").split("/")]
    current = value
    for key in keys[:-1]:
        if key not in current:
            current[key] = {}
        if not isinstance(current[key], dict):
            raise ValueError("Configuration pointer overlaps a non-object field")
        current = current[key]
    current[keys[-1]] = deepcopy(item)


def _numeric(value):
    if isinstance(value, bool):
        raise ValueError("Boolean is not a policy quantity")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise ValueError("Policy quantity must be numeric") from error
    if not result.is_finite():
        raise ValueError("Policy quantity must be finite")
    return result


def resolve_owner(owner: str, parent: dict, child: dict, rules: OwnerRuleSet):
    if owner != rules.capability:
        raise ValueError("Owner rule set binds a different capability")
    approved = {rule.pointer: rule for rule in rules.rules}
    if len(approved) != len(rules.rules):
        raise ValueError("Owner rules contain duplicate pointers")
    if any(a != b and b.startswith(a + "/") for a in approved for b in approved):
        raise ValueError("Owner rules contain overlapping pointers")

    def leaf_paths(node, path=""):
        for key, value in node.items():
            pointer = path + "/" + key.replace("~", "~0").replace("/", "~1")
            if pointer in approved or not isinstance(value, dict) or not value:
                yield pointer
            else:
                yield from leaf_paths(value, pointer)

    for pointer in leaf_paths(child):
        if pointer not in approved:
            raise ValueError(f"Unreviewed application override at {owner}{pointer}")
    result = deepcopy(parent)
    provenance = []
    for pointer, rule in approved.items():
        old, chosen = pointer_get(parent, pointer), pointer_get(child, pointer)
        changed = chosen is not ABSENT and (old is ABSENT or canonical_bytes(old) != canonical_bytes(chosen))
        if chosen is ABSENT:
            if old is not ABSENT:
                provenance.append(FieldProvenance(
                    owner=owner, pointer=pointer, origin="parent",
                    rule_operation=rule.operation, rule_set_digest=rules.publication_digest,
                    effect=rule.effect, inherited=True, changed=False,
                ))
            continue
        if chosen is None and not rule.nullable:
            raise ValueError(f"Null cannot erase {owner}{pointer}")
        operation = rule.operation
        value = chosen
        if operation == "locked":
            if old is ABSENT or changed:
                raise ValueError(f"Inherited field is locked at {owner}{pointer}")
            value = old
        elif operation == "allowed_subset":
            if not isinstance(chosen, list) or old is ABSENT or not isinstance(old, list):
                raise ValueError("Allowed-set rule requires inherited and chosen arrays")
            if any(item not in old for item in chosen):
                raise ValueError(f"Application cannot expand the allowed set at {owner}{pointer}")
            value = sorted(chosen, key=canonical_bytes)
        elif operation == "required_union":
            if not isinstance(chosen, list) or (old is not ABSENT and not isinstance(old, list)):
                raise ValueError("Required-set rule requires arrays")
            value = sorted({canonical_bytes(item): item for item in [*(old if old is not ABSENT else []), *chosen]}.values(), key=canonical_bytes)
        elif operation in {"maximum", "minimum"}:
            if old is ABSENT:
                raise ValueError("Numeric strengthening requires an inherited bound")
            old_number, new_number = _numeric(old), _numeric(chosen)
            if (operation == "maximum" and new_number > old_number) or (
                operation == "minimum" and new_number < old_number
            ):
                raise ValueError(f"Application weakens the inherited bound at {owner}{pointer}")
        elif operation == "require_true":
            if not isinstance(chosen, bool) or (old is not ABSENT and not isinstance(old, bool)):
                raise ValueError("Required enablement must use strict booleans")
            if old is True and chosen is not True:
                raise ValueError(f"Required control cannot be disabled at {owner}{pointer}")
        elif operation == "strength":
            if old is ABSENT or old not in rule.strength_order or chosen not in rule.strength_order:
                raise ValueError("Unsupported owner posture")
            if rule.strength_order.index(chosen) < rule.strength_order.index(old):
                raise ValueError(f"Application weakens the inherited posture at {owner}{pointer}")
        elif operation == "retention":
            number = _numeric(chosen)
            if rule.minimum is None or rule.maximum is None:
                raise ValueError("Retention requires reviewed minimum and maximum")
            if _numeric(rule.minimum) > _numeric(rule.maximum):
                raise ValueError("Legal/privacy retention requirements conflict")
            if not _numeric(rule.minimum) <= number <= _numeric(rule.maximum):
                raise ValueError(f"Retention falls outside approved requirements at {owner}{pointer}")
        elif operation == "owner_proof" and changed:
            raise ValueError(f"Owner semantic proof required at {owner}{pointer}")
        pointer_set(result, pointer, value)
        provenance.append(FieldProvenance(
            owner=owner, pointer=pointer, origin="application" if changed else "parent",
            rule_operation=operation, rule_set_digest=rules.publication_digest,
            effect=rule.effect, inherited=not changed, changed=changed,
        ))
    return result, tuple(provenance)
