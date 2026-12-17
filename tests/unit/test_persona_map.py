"""One owner for the persona -> Console group map (plan 24.5 U6): config/roles.json `personas`.

The IAM catalog personas, the token catalog personas and the Console menu adapter (web personas.ts) are tested
equal to it. Owner decision B (2026-11-11): the Console API role `admin` stays (the Controller, console-admin); the
catalogs' persona for console-identity-admin is `identity-admin`, and there is no second name for it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLES = json.loads((ROOT / "apps/console/infra/config/roles.json").read_text(encoding="utf-8"))
PERSONAS = ROLES["personas"]
IAM = yaml.safe_load((ROOT / "apps/console/infra/iam-catalog/aigp-iam.yaml").read_text(encoding="utf-8"))
TOKENS = yaml.safe_load((ROOT / "apps/console/infra/token-catalog/aigp-tokens.yaml").read_text(encoding="utf-8"))
PERSONAS_TS = (ROOT / "apps/console/web/src/navigation/personas.ts").read_text(encoding="utf-8")


def test_every_persona_group_is_a_role_table_group_and_every_group_has_a_persona():
    groups = {group for persona in PERSONAS.values() for group in persona["groups"]}
    assert groups == set(ROLES["role_actions"])
    assert "admin" not in PERSONAS  # decision B: `admin` is only the Console API role (the Controller)


def test_the_iam_catalog_personas_are_the_role_table_personas():
    assert {name: persona["console_groups"] for name, persona in IAM["personas"].items()} == \
        {name: persona["groups"] for name, persona in PERSONAS.items()}


def test_the_token_catalog_names_only_role_table_personas():
    for entry in TOKENS["tokens"]:
        assert set(entry["personas"]) <= {*PERSONAS, "workload"}, entry["id"]


def test_a_token_with_actions_grants_exactly_the_personas_whose_groups_hold_one():
    listed = [entry for entry in TOKENS["tokens"] if "actions" in entry]
    assert {entry["id"] for entry in listed} >= {"temporal-approved-read-token", "onboarding-cursor-key"}
    for entry in listed:
        holders = [name for name, persona in PERSONAS.items()
                   if any(set(ROLES["role_actions"][group]) & set(entry["actions"]) for group in persona["groups"])]
        assert entry["personas"] == holders, entry["id"]


def test_the_console_menu_adapter_maps_each_group_to_its_role_table_persona():
    table = re.search(r"const personaOfRole: Record<string, Persona> = \{(.*?)\n\};", PERSONAS_TS, re.S).group(1)
    mapped = dict(re.findall(r'"?([\w-]+)"?: "(\w+)"', table))
    expected = {group: persona["console_persona"] for persona in PERSONAS.values() for group in persona["groups"]}
    assert {role: persona for role, persona in mapped.items() if role.startswith("console-")} == expected
