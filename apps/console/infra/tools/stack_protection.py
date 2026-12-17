"""Stack tiers, data-stack protection and the Guard hook rule bundles (plan X-5).

- `tier` / `tier_tags`: the `aigp:lifecycle-tier` of a template, from stack-tiers.toml; unknown fails closed.
- `stack_policy`: the data-tier stack policy (no replace or delete of a protected resource type).
- `protect`: after a deploy, set termination protection and the stack policy on a data-tier stack,
  then read both back; any difference raises.
- `bundle`: write the two rule objects the hooks read from S3 (stack: common.guard + stack.guard
  as one zip; resource: resource.guard) and return their SHA-256.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
import zipfile
from pathlib import Path

INFRA = Path(__file__).resolve().parents[1]
TIERS_FILE = INFRA / "stack-tiers.toml"
TIERS = ("data", "permanent", "use-case", "temporary")
TIER_TAG = "aigp:lifecycle-tier"
STACK_BUNDLE = (INFRA / "guard/common.guard", INFRA / "guard-hook/stack.guard")
RESOURCE_RULES = INFRA / "guard-hook/resource.guard"


def load(path: Path = TIERS_FILE) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def tier(name: str, config: dict | None = None) -> str:
    """Tier of a template stem (or an inline stack name); a name without a tier is refused."""
    config = load() if config is None else config
    value = {**config["templates"], **config.get("inline", {})}.get(name)
    if value not in TIERS:
        raise ValueError(f"No lifecycle tier for {name!r} in stack-tiers.toml")
    return value


def tier_tags(name: str, config: dict | None = None) -> dict[str, str]:
    return {TIER_TAG: tier(name, config)}


def stack_policy(config: dict | None = None) -> str:
    config = load() if config is None else config
    return json.dumps({"Statement": [
        {"Effect": "Allow", "Action": "Update:*", "Principal": "*", "Resource": "*"},
        {"Effect": "Deny", "Action": ["Update:Replace", "Update:Delete"], "Principal": "*", "Resource": "*",
         "Condition": {"StringEquals": {"ResourceType": config["stack_policy"]["protected_types"]}}},
    ]}, sort_keys=True)


def protect(cfn, stack_name: str, name: str, config: dict | None = None) -> bool:
    """Protect a data-tier stack; returns False (and calls nothing) for every other tier."""
    config = load() if config is None else config
    if tier(name, config) != "data":
        return False
    policy = stack_policy(config)
    cfn.update_termination_protection(StackName=stack_name, EnableTerminationProtection=True)
    cfn.set_stack_policy(StackName=stack_name, StackPolicyBody=policy)
    stack = cfn.describe_stacks(StackName=stack_name)["Stacks"][0]
    body = cfn.get_stack_policy(StackName=stack_name).get("StackPolicyBody") or "{}"
    if stack.get("EnableTerminationProtection") is not True or json.loads(body) != json.loads(policy):
        raise RuntimeError(f"Read-back of {stack_name} protection differs from what was set")
    return True


def bundle(output: Path) -> dict[str, str]:
    """Write stack-rules.zip and resource.guard (byte-stable) and return name -> SHA-256."""
    output.mkdir(parents=True, exist_ok=True)
    stack = output / "stack-rules.zip"
    with zipfile.ZipFile(stack, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in STACK_BUNDLE:
            entry = zipfile.ZipInfo(path.name, date_time=(1980, 1, 1, 0, 0, 0))
            archive.writestr(entry, path.read_bytes(), zipfile.ZIP_DEFLATED)
    resource = output / RESOURCE_RULES.name
    resource.write_bytes(RESOURCE_RULES.read_bytes())
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in (stack, resource)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("bundle", help="Build the hook rule objects.").add_argument(
        "--output", type=Path, default=Path("build/guard-hook"))
    commands.add_parser("tier", help="Print a template's tier.").add_argument("name")
    args = parser.parse_args(argv)
    if args.command == "bundle":
        print(json.dumps(bundle(args.output), indent=2, sort_keys=True))
    else:
        print(tier(args.name))
    return 0


if __name__ == "__main__":
    sys.exit(main())
