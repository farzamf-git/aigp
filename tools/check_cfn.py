#!/usr/bin/env python3
"""Check every Console CloudFormation template offline: cfn-lint, its own guard file,
the generic guard rules, the retained-key rule (K3), the pinned-version rule (L1), the Console auth-mode rule (A1)
and the async-hop list (G4).
With --change-set, check saved DescribeChangeSet JSON against the create-time-only list (F1.2).
Fails closed on any finding."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from cfnlint.decode import decode

ROOT = Path(__file__).resolve().parents[1]
INFRA = ROOT / "apps/console/infra"
COMMON_GUARD = "common.guard"
# Templates that passed, keyed by every input of their check (template_key); skipped next time.
CACHE = ROOT / "build/check-cfn-cache.json"
BINDING = INFRA / "use-case-binding.yaml"
RETAINED = {"Retain", "RetainExceptOnCreate", "Snapshot"}
# G4: resource types and SAM function event types that add an asynchronous hop.
ASYNC_HOP_TYPES = {
    "AWS::SQS::Queue",
    "AWS::Lambda::EventSourceMapping",
    "AWS::Pipes::Pipe",
    "AWS::Events::Rule",
    "AWS::KinesisFirehose::DeliveryStream",
}
SAM_ASYNC_EVENTS = {
    "SQS",
    "DynamoDB",
    "Kinesis",
    "MSK",
    "MQ",
    "Schedule",
    "ScheduleV2",
    "EventBridgeRule",
    "CloudWatchEvent",
}

# cfn-lint checks waived per template, each with its reason. Warnings fail otherwise.
LINT_IGNORES: dict[str, tuple[str, ...]] = {
    # W1030/W1033: ARN (list) parameters default to "" and are used only under conditions that require a value.
    # W2001: SourceRevision is no resource's input; shared_gateway_bootstrap.validate reads it from the role and
    # foundation parameters at deploy time to bind the pair to one reviewed commit (DR24 C4).
    # W1031: the interceptor grants Sub "<function>:*" (DR35); the function parameters are empty only outside Final,
    # where QualifiedFinalInterceptors requires both and the statement is removed otherwise.
    "shared-gateway-execution-role.yaml": ("W1030", "W1031", "W1033", "W2001"),
    "shared-services.yaml": ("W2001",),
    # W8003: an include's fixed parameter (shared-identity GatewayInvokeScope "true", CreateGroups "false") leaves its
    # condition and rule constant in the composed use-case binding (T8.12); the included template keeps them live.
    "use-case-binding.yaml": ("W8003",),
}


def _references(value: object) -> set[str]:
    """Logical IDs a value points at through Ref, Fn::GetAtt or Fn::Sub."""
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "Ref" and isinstance(item, str):
                found.add(item)
            elif key == "Fn::GetAtt":
                target = item[0] if isinstance(item, list) else str(item).split(".", 1)[0]
                found.add(str(target))
            elif key == "Fn::Sub":
                text = item[0] if isinstance(item, list) else item
                if isinstance(text, str):
                    found.update(
                        part.split("}", 1)[0].split(".", 1)[0] for part in text.split("${")[1:]
                    )
                found |= _references(item)
            else:
                found |= _references(item)
    elif isinstance(value, list):
        for item in value:
            found |= _references(item)
    return found


def retained_key_findings(template: dict) -> list[str]:
    """K3: a KMS key that a retained resource uses must itself be retained."""
    resources = template.get("Resources") or {}
    keys = {name for name, body in resources.items() if body.get("Type") == "AWS::KMS::Key"}
    findings = []
    for name, body in resources.items():
        policy = body.get("DeletionPolicy")
        # A parameter-driven policy is retained in the production profile.
        if name in keys or not (isinstance(policy, dict) or policy in RETAINED):
            continue
        for key in sorted(_references(body.get("Properties") or {}) & keys):
            key_body = resources[key]
            if key_body.get("DeletionPolicy") not in RETAINED - {"Snapshot"} or (
                key_body.get("UpdateReplacePolicy") != "Retain"
            ):
                findings.append(f"K3: retained {name} uses {key}, which is not retained")
    return findings


def pinned_version_findings(template: dict) -> list[str]:
    """L1: a Lambda version a stack output publishes is pinned by another stack, so a replacement must not delete it
    (np 2026-11-12: aigp-np-hookup still invoked :2 after aigp-np-test-call replaced it): Retain on delete and
    replace. Teardown still removes it: its function must be in this template and deleted with the stack, and
    DeleteFunction without a qualifier deletes every version."""
    resources = template.get("Resources") or {}
    published = _references(template.get("Outputs") or {})
    findings = []
    for name, body in resources.items():
        if body.get("Type") != "AWS::Lambda::Version" or name not in published:
            continue
        if body.get("DeletionPolicy") != "Retain" or body.get("UpdateReplacePolicy") != "Retain":
            findings.append(f"L1: {name} is a published pinned version; it needs DeletionPolicy and "
                            "UpdateReplacePolicy Retain")
        function = (body.get("Properties") or {}).get("FunctionName")
        target = resources.get(function.get("Ref")) if isinstance(function, dict) else None
        if not target or target.get("Type") != "AWS::Lambda::Function" or (
            target.get("DeletionPolicy", "Delete") != "Delete"
        ):
            findings.append(f"L1: {name} must name (Ref) a function of this template that the stack deletes, "
                            "so teardown removes its retained versions")
    return findings


def console_auth_mode_findings(template: dict) -> list[str]:
    """A1 (S4): every function that packages aigp_console_api sets AIGP_CONSOLE_AUTH_MODE to oidc; the API refuses a
    missing mode and development inside Lambda (auth.console_auth_mode), so a gap fails the deploy here first."""
    findings = []
    for name, body in (template.get("Resources") or {}).items():
        properties = body.get("Properties") or {}
        if body.get("Type") not in {"AWS::Lambda::Function", "AWS::Serverless::Function"} or not str(
            properties.get("Handler", "")
        ).startswith("aigp_console_api."):
            continue
        variables = (properties.get("Environment") or {}).get("Variables") or {}
        if variables.get("AIGP_CONSOLE_AUTH_MODE") != "oidc":
            findings.append(f"A1: {name} packages aigp_console_api; it needs AIGP_CONSOLE_AUTH_MODE: oidc")
    return findings


def async_hops(template: dict) -> set[tuple[str, str]]:
    """(resource, type) for every asynchronous hop a template declares (G4)."""
    hops = set()
    for name, body in (template.get("Resources") or {}).items():
        kind = body.get("Type")
        if kind in ASYNC_HOP_TYPES:
            hops.add((name, kind))
        if kind == "AWS::Serverless::Function":
            for event, spec in ((body.get("Properties") or {}).get("Events") or {}).items():
                if spec.get("Type") in SAM_ASYNC_EVENTS:
                    hops.add((f"{name}/Events/{event}", spec["Type"]))
    return hops


def async_hop_findings(found: dict[str, set[tuple[str, str]]], entries: list[dict]) -> list[str]:
    """G4: each hop needs an entry with a written reason; an entry without its hop is stale."""
    listed = {}
    findings = []
    for entry in entries:
        key = (entry.get("template"), entry.get("resource"), entry.get("type"))
        if not str(entry.get("reason") or "").strip():
            findings.append(f"G4: {key[0]} {key[1]} ({key[2]}) has no reason")
        listed[key] = entry
    present = {(template, name, kind) for template, hops in found.items() for name, kind in hops}
    findings += [
        f"G4: {t} {n} ({k}) is an async hop with no reason: entry"
        for t, n, k in sorted(present - set(listed))
    ]
    findings += [
        f"G4: {t} {n} ({k}) is listed but no longer exists"
        for t, n, k in sorted(set(listed) - present)
    ]
    return findings


def change_set_findings(change_set: dict, rules: dict) -> list[str]:
    """F1.2: no create-time-only property changes and no replacement of protected resources."""
    findings = []
    prefixes = tuple(rules.get("no_replacement_prefixes") or ())
    frozen = rules.get("properties") or {}
    for change in change_set.get("Changes") or []:
        resource = change.get("ResourceChange") or {}
        kind, name = resource.get("ResourceType", ""), resource.get("LogicalResourceId", "")
        if resource.get("Action") != "Modify":
            continue
        if resource.get("Replacement") in {"True", "Conditional"} and kind.startswith(prefixes):
            findings.append(f"F1.2: {name} ({kind}) would be replaced ({resource['Replacement']})")
        for detail in resource.get("Details") or []:
            target = detail.get("Target") or {}
            prop = str(target.get("Name") or "").split(".", 1)[0]
            if target.get("Attribute") == "Properties" and prop in frozen.get(kind, ()):
                findings.append(f"F1.2: {name} ({kind}) changes create-time-only {prop}")
    return sorted(set(findings))


def check_template(template: Path, guards: Path, guard_binary: str) -> list[str]:
    findings = []
    own_guard = guards / f"{template.stem}.guard"
    if not own_guard.is_file():
        return [f"no guard file {own_guard.name}"]
    lint = [str(Path(sys.executable).parent / "cfn-lint"), "--format", "parseable"]
    ignores = LINT_IGNORES.get(template.name, ())
    if ignores:
        lint += ["--ignore-checks", *ignores]
    result = subprocess.run([*lint, "--", str(template)], capture_output=True, text=True)
    if result.returncode != 0:
        findings.append(f"cfn-lint:\n{result.stdout}{result.stderr}".rstrip())
    result = subprocess.run(
        [
            guard_binary,
            "validate",
            "--rules",
            str(guards / COMMON_GUARD),
            "--rules",
            str(own_guard),
            "--data",
            str(template),
            "--show-summary",
            "fail",
            "--output-format",
            "single-line-summary",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        findings.append(f"cfn-guard:\n{result.stdout}{result.stderr}".rstrip())
    parsed, errors = decode(str(template))
    if errors or parsed is None:
        findings.append(f"parse: {errors}")
    else:
        findings += retained_key_findings(parsed)
        findings += pinned_version_findings(parsed)
        findings += console_auth_mode_findings(parsed)
    return findings


def _renderer():
    spec = importlib.util.spec_from_file_location("check_cfn_iam_render", INFRA / "tools/iam_render.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _render_inputs(template: Path) -> list[Path]:
    """The renderer and its inputs when the template has catalog-rendered roles, platform scopes or key tags
    (tools/iam_render.py), else none."""
    render = _renderer()
    grants = sorted(render.GRANTS.glob(f"{template.stem}.*.yaml"))
    text = template.read_text(encoding="utf-8")
    markers = "Aigp::" in text  # platform scopes, key tags or included templates (the use-case binding)
    included = [render.TEMPLATES / name for name in re.findall(r"^\s+Template: (\S+)$", text, re.M)] \
        if "Aigp::Include" in text else []
    return ([INFRA / "tools/iam_render.py", render.CATALOG, render.REQUIREMENTS, render.TOKENS, *grants,
             *sorted(render.MATRIX.glob(f"{template.stem}.*.yaml")),
             *[path for item in included for path in (item, *_render_inputs(item))]] if grants or markers else [])


class _Tagged(dict):
    """A short-form intrinsic (``!GetAtt A.B``) that dumps back as it was written, so the guard rules see it as is."""

    tag = ""


class _Loader(yaml.SafeLoader):
    pass


class _Dumper(yaml.SafeDumper):
    def ignore_aliases(self, data: object) -> bool:
        return True


def _construct(loader: yaml.SafeLoader, suffix: str, node: yaml.Node) -> _Tagged:
    value = (loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode)
             else loader.construct_sequence(node) if isinstance(node, yaml.SequenceNode)
             else loader.construct_mapping(node))
    item = _Tagged({suffix if suffix in ("Ref", "Condition") else f"Fn::{suffix}": value})
    item.tag = suffix
    return item


def _represent(dumper: yaml.SafeDumper, item: _Tagged) -> yaml.Node:
    (value,) = item.values()
    tag = f"!{item.tag}"
    if isinstance(value, list):
        return dumper.represent_sequence(tag, value)
    if isinstance(value, dict):
        return dumper.represent_mapping(tag, value)
    return dumper.represent_scalar(tag, value)


_Loader.add_multi_constructor("!", _construct)
_Dumper.add_representer(_Tagged, _represent)


def rendered_copy(template: Path, folder: Path) -> Path:
    """The template as host.py plans it: with rendered roles, a YAML copy (same file name) in ``folder``."""
    if not _render_inputs(template):
        return template
    body = _renderer().rendered(template, load=lambda path: yaml.load(path.read_text(encoding="utf-8"), _Loader))
    copy = folder / template.name
    copy.write_text(yaml.dump(body, Dumper=_Dumper, sort_keys=False, width=120), encoding="utf-8")
    return copy


def template_key(template: Path, guards: Path, guard_version: str) -> str:
    """Digest of everything check_template's verdict depends on: the template (and its renderer inputs), both guard
    files, this checker (rules and lint waivers), the locked Python tools (cfn-lint) and cfn-guard."""
    digest = hashlib.sha256(guard_version.encode())
    for path in (
        Path(__file__).resolve(),
        ROOT / "uv.lock",
        template,
        *_render_inputs(template),
        guards / COMMON_GUARD,
        guards / f"{template.stem}.guard",
    ):
        digest.update(path.name.encode())
        digest.update(hashlib.sha256(path.read_bytes()).digest() if path.is_file() else b"-")
    return digest.hexdigest()


def _cached(path: Path | None) -> set[str]:
    if path is None or not path.is_file():
        return set()
    data = json.loads(path.read_text(encoding="utf-8"))
    return set(data["passed"]) if data.get("schema_version") == "1" else set()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--templates", type=Path, default=INFRA / "templates")
    parser.add_argument("--guards", type=Path, default=INFRA / "guard")
    parser.add_argument("--async-hops", type=Path, default=INFRA / "async-hops.yaml")
    parser.add_argument("--create-time-only", type=Path, default=INFRA / "create-time-only.yaml")
    parser.add_argument("--change-set", type=Path, nargs="+", help="Saved DescribeChangeSet JSON.")
    parser.add_argument("--cache", type=Path, default=CACHE, help="Passed-template cache.")
    parser.add_argument("--no-cache", action="store_true", help="Check every template again.")
    args = parser.parse_args(argv)
    if args.change_set:
        rules = yaml.safe_load(args.create_time_only.read_text(encoding="utf-8"))
        failed = False
        for path in args.change_set:
            findings = change_set_findings(json.loads(path.read_text(encoding="utf-8")), rules)
            failed |= bool(findings)
            print(f"{'FAIL' if findings else 'PASS'} {path.name}")
            for finding in findings:
                print(f"  {finding}")
        return 1 if failed else 0
    guard_binary = shutil.which("cfn-guard")
    if guard_binary is None:
        print("cfn-guard is not installed; install it explicitly first.", file=sys.stderr)
        return 1
    # The use-case binding (T8.12) lives outside templates/ (it is only planned composed); lint its rendered form too.
    templates = sorted(args.templates.glob("*.yaml")) + ([BINDING] if args.templates == INFRA / "templates" else [])
    if not templates or not (args.guards / COMMON_GUARD).is_file():
        print(f"No templates in {args.templates} or no {COMMON_GUARD}.", file=sys.stderr)
        return 1
    stems = {template.stem for template in templates}
    orphans = sorted(
        guard.name
        for guard in args.guards.glob("*.guard")
        if guard.name != COMMON_GUARD and guard.stem not in stems
    )
    failed = bool(orphans)
    for orphan in orphans:
        print(f"FAIL {orphan}: guard file without a template")
    cache = None if args.no_cache else args.cache
    passed = _cached(cache)
    version = subprocess.run([guard_binary, "--version"], capture_output=True, text=True).stdout
    still_passing = set()
    hops = {}
    folder = Path(tempfile.mkdtemp(prefix="check-cfn-"))
    for template in templates:
        key = template_key(template, args.guards, version)
        unchanged = key in passed
        source = rendered_copy(template, folder)
        findings = [] if unchanged else check_template(source, args.guards, guard_binary)
        parsed, _ = decode(str(source))
        hops[template.name] = async_hops(parsed or {})
        failed |= bool(findings)
        if not findings:
            still_passing.add(key)
        note = " (unchanged since it passed)" if unchanged else ""
        print(f"{'FAIL' if findings else 'PASS'} {template.name}{note}")
        for finding in findings:
            print(f"  {finding}")
    shutil.rmtree(folder)
    entries = (yaml.safe_load(args.async_hops.read_text(encoding="utf-8")) or {}).get("hops") or []
    findings = async_hop_findings(hops, entries)
    failed |= bool(findings)
    print(f"{'FAIL' if findings else 'PASS'} {args.async_hops.name}")
    for finding in findings:
        print(f"  {finding}")
    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"schema_version": "1", "passed": sorted(still_passing)}) + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
