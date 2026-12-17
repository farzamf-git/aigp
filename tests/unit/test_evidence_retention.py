from pathlib import Path

import yaml

ROOT = Path(__file__).parents[2]


def test_every_retention_rule_has_one_owner_that_exists():
    rules = yaml.safe_load((ROOT / "apps/console/infra/config/evidence-retention.yaml").read_text())["rules"]
    assert len({rule["kind"] for rule in rules}) == len(rules)
    for rule in rules:
        assert ("owner" in rule) != ("days" in rule), rule["kind"]
        assert "owner" not in rule or (ROOT / rule["owner"]).is_file(), rule["owner"]
