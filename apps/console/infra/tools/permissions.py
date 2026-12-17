"""Permissions a CloudFormation resource type needs to deploy: the one reader, holding no data of its own.

The data has one owner each:

- the IAM module (``blueprints/delivery/iam/manifests/deploy-time/AWS.<Service>.<Type>.yaml``): the registry
  handler permissions (``aws cloudformation describe-type``, ``handlers.*.permissions``) without key actions, with
  the schema digest, the fetch date and the type's AWS documentation page (``doc``), plus ``overlay``: what the
  registry does not list or lists under another handler, each with its evidence; ``action-names.yaml`` maps the
  registry's non-IAM spellings to the IAM actions that authorize them. Run-time needs are the IAM module's
  ``run_time_permissions`` (harness-permissions.yaml).
- the KMS module (``apps/console/infra/kms-access-matrix/references/resource-type-key-actions.yaml``): the key
  actions per type (the registry's kms actions, plus key overlays).

Non-IAM facts (transform expansion, key property, async states, fixed names, compatibility) stay in
``resource-requirements/`` (``tools/resource_requirements.py``). Consumers: the deploy coverage gate, the np
rehearsal fakes and ``deploy_preflight.py`` (this module is its requirements port: ``get`` and ``deploy_actions``).

``refresh`` is read-only: it runs ``aws cloudformation describe-type`` as ``aigp-np-live-check`` (or reads saved
``describe-type`` JSON with ``--describe-dir``) and prints the drift of every type's registry permissions (IAM file
and key table together); it exits 1 on any drift. ``--write`` rewrites only ``registry`` and ``deploy`` of the IAM
files and ``registry`` of the key table. ``research <type>`` prints the AWS documentation pages on a type's
permissions, for the reviewer who records them in the IAM module before its first deploy.
Stdlib, PyYAML and pydantic only.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parents[4]
IAM_FOLDER = ROOT / "blueprints/delivery/iam/manifests/deploy-time"
KEY_ACTIONS = ROOT / "apps/console/infra/kms-access-matrix/references/resource-type-key-actions.yaml"
HANDLERS = ("create", "read", "update", "delete", "list")
Handler = Literal["create", "read", "update", "delete", "list"]
CFN_DOC = "https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-{}-{}.html"


def _sibling(name: str):
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


rr = _sibling("resource_requirements")


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Registry(Record):
    schema_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    time_created: str
    fetched: str


class Overlay(Record):
    handlers: tuple[Handler, ...]
    actions: tuple[str, ...]
    evidence: str


class DeployTime(Record):
    """One IAM-module file: a type's non-key deploy-time permissions."""

    type: str
    doc: str = Field(pattern=r"^https://docs\.aws\.amazon\.com/")
    registry: Registry
    deploy: dict[Handler, tuple[str, ...]]
    overlay: tuple[Overlay, ...] = ()


class KeyActions(Record):
    """One KMS-module entry: a type's key actions and the condition keys its key calls carry (encryption context,
    ``kms:ViaService``), each with what the value is."""

    registry: dict[Handler, tuple[str, ...]] = {}
    overlay: tuple[Overlay, ...] = ()
    conditions: dict[str, str] = {}


def get(resource_type: str):
    """The type's non-IAM facts (resource-requirements), for the preflight port."""
    return rr.get(resource_type)


@cache
def action_names(folder: Path = IAM_FOLDER) -> dict[str, tuple[str, ...]]:
    body = yaml.safe_load((folder / "action-names.yaml").read_text(encoding="utf-8"))
    return {name: tuple(item["iam"]) for name, item in body["names"].items()}


def _normal(actions: Iterable[str], folder: Path) -> set[str]:
    names = action_names(folder)
    return {iam for action in actions for iam in names.get(action, (action,))}


@cache
def deploy_time(resource_type: str, folder: Path = IAM_FOLDER) -> DeployTime:
    """A registry type's IAM-module file; a type without one raises ``FileNotFoundError`` (fail closed)."""
    path = folder / rr.file_name(resource_type)
    item = DeployTime.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    if item.type != resource_type:
        raise ValueError(f"{path.name} describes {item.type}, not {resource_type}")
    if any(a.startswith("kms:") for actions in item.deploy.values() for a in actions):
        raise ValueError(f"{path.name} lists key actions; they belong to the KMS module ({KEY_ACTIONS.name})")
    return item


@cache
def key_table(path: Path = KEY_ACTIONS) -> dict[str, KeyActions]:
    body = yaml.safe_load(path.read_text(encoding="utf-8"))["types"]
    table = {kind: KeyActions.model_validate(item) for kind, item in body.items()}
    wrong = sorted(f"{kind}:{a}" for kind, item in table.items()
                   for a in [*(a for v in item.registry.values() for a in v), *(a for o in item.overlay for a in o.actions)]
                   if not a.startswith("kms:"))
    if wrong:
        raise ValueError(f"{path.name} lists non-key actions: {', '.join(wrong)}")
    return table


def deploy_actions(resource_type: str, handlers: Iterable[str] = HANDLERS, *, scope: str | None = None,
                   folder: Path = IAM_FOLDER, keys: Path = KEY_ACTIONS) -> set[str]:
    """IAM actions the deploying principal needs for ``handlers``, normalized to IAM names: ``scope="resource"`` the
    IAM module's (registry + overlay), ``scope="key"`` the KMS module's (on the type's key), ``None`` both."""
    handlers = set(handlers)
    found: set[str] = set()
    for kind in rr.expanded(resource_type):
        if scope in (None, "resource"):
            item = deploy_time(kind, folder)
            found |= {a for h in handlers for a in item.deploy.get(h, ())}
            found |= {a for entry in item.overlay if handlers & set(entry.handlers) for a in entry.actions}
        if scope in (None, "key"):
            key = key_table(keys).get(kind, KeyActions())
            found |= {a for h in handlers for a in key.registry.get(h, ())}
            found |= {a for entry in key.overlay if handlers & set(entry.handlers) for a in entry.actions}
    return _normal(found, folder)


# --- refresh (read-only) ---------------------------------------------------------------------------------------


def _describe(resource_type: str, describe_dir: Path | None) -> dict:
    if describe_dir is not None:
        return json.loads((describe_dir / (resource_type.replace("::", ".") + ".json")).read_text(encoding="utf-8"))
    # The profile is named after an environment's live-check role (np-aws-config.template); its data file owns the name.
    spec = importlib.util.spec_from_file_location("aigp_permissions_environments", Path(__file__).with_name("environments.py"))
    environments = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(environments)
    roles = sorted({environments.load(name)["live_runner"]["live_check_role"] for name in environments.known()})
    profile = os.environ.get("AWS_PROFILE", roles[0] if len(roles) == 1 else "")
    if profile not in roles:
        raise SystemExit(f"refresh runs only as a live-check role {roles}, not {profile or 'no AWS_PROFILE'}")
    environment = {**os.environ, "AWS_PROFILE": profile}
    result = subprocess.run(["aws", "cloudformation", "describe-type", "--type", "RESOURCE", "--type-name",
                             resource_type, "--output", "json"], capture_output=True, text=True, env=environment)
    if result.returncode:
        raise SystemExit(f"describe-type {resource_type}: {result.stderr.strip()}")
    return json.loads(result.stdout)


def registry_view(described: dict, fetched: str) -> tuple[Registry, dict[str, list[str]]]:
    schema = described["Schema"]
    handlers = json.loads(schema).get("handlers", {})
    deploy = {h: sorted(set(handlers[h].get("permissions", []))) for h in HANDLERS if h in handlers}
    registry = Registry(schema_sha256=hashlib.sha256(schema.encode()).hexdigest(),
                        time_created=str(described.get("TimeCreated", "")), fetched=fetched)
    return registry, deploy


def _dump(body) -> str:
    return yaml.safe_dump(body, sort_keys=False, width=120, default_flow_style=None)


def refresh(folder: Path = IAM_FOLDER, keys: Path = KEY_ACTIONS, *, describe_dir: Path | None = None,
            write: bool = False, types: Iterable[str] | None = None, today: str | None = None) -> list[str]:
    """The drift lines between the registry and the IAM files plus the key table (empty when none); ``write``
    updates them (non-key actions to the IAM file, kms actions to the key table)."""
    today = today or datetime.now(UTC).date().isoformat()
    drift: list[str] = []
    key_text = keys.read_text(encoding="utf-8")
    key_body = yaml.safe_load(key_text)
    paths = sorted(folder.glob("AWS.*.yaml")) if types is None else [folder / rr.file_name(t) for t in types]
    for path in paths:
        body = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else None
        resource_type = body["type"] if body else path.stem.replace(".", "::")
        registry, deploy = registry_view(_describe(resource_type, describe_dir), today)
        key_entry = key_body["types"].get(resource_type, {})
        current = {h: [*(body or {}).get("deploy", {}).get(h, []), *key_entry.get("registry", {}).get(h, [])]
                   for h in HANDLERS}
        for handler in HANDLERS:
            old, new = set(current.get(handler, [])), set(deploy.get(handler, []))
            drift += [f"{resource_type} {handler} +{a}" for a in sorted(new - old)]
            drift += [f"{resource_type} {handler} -{a}" for a in sorted(old - new)]
        if body is None:
            drift.append(f"{resource_type}: no deploy-time permissions file")
        if write and (body is None or any(sorted(set(current[h])) != deploy.get(h, []) for h in HANDLERS)):
            _, service, name = resource_type.split("::")
            body = body or {"type": resource_type, "doc": CFN_DOC.format(service.lower(), name.lower())}
            body.update(registry=registry.model_dump(),
                        deploy={h: [a for a in v if not a.startswith("kms:")] for h, v in deploy.items()})
            header = f"# {resource_type}: deploy-time permissions (registry handlers + overlay), IAM module (README.md).\n"
            path.write_text(header + _dump(body), encoding="utf-8")
            kms = {h: [a for a in v if a.startswith("kms:")] for h, v in deploy.items()}
            kms = {h: v for h, v in kms.items() if v}
            if kms:
                key_body["types"].setdefault(resource_type, {})["registry"] = kms
            elif resource_type in key_body["types"]:
                key_body["types"][resource_type].pop("registry", None)
                if not key_body["types"][resource_type]:
                    del key_body["types"][resource_type]
    if write:
        header = "".join(line for line in key_text.splitlines(keepends=True) if line.startswith("#"))
        keys.write_text(header + _dump(key_body), encoding="utf-8")
    return drift


DOCS_SEARCH = "https://proxy.search.docs.aws.amazon.com/search"
RESEARCH_QUERIES = ("{type} IAM permissions", "{service} service role permissions", "{service} {name} permissions")


def _docs_search(query: str) -> dict:
    """One query to the AWS documentation search (read-only POST of the query; no credentials)."""
    import urllib.request

    body = json.dumps({"textQuery": {"input": query}, "contextAttributes": [{"key": "domain",
                       "value": "docs.aws.amazon.com"}], "acceptSuggestionBody": "RawText", "locales": ["en_us"]})
    request = urllib.request.Request(DOCS_SEARCH, data=body.encode(), headers={"Content-Type": "application/json"},
                                     method="POST")
    with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - fixed https endpoint
        return json.loads(response.read())


def research(resource_type: str, *, search=_docs_search, limit: int = 5) -> list[str]:
    """``title | url`` lines of the AWS pages on the type's permissions, each query's top ``limit``, each page once."""
    _, service, name = resource_type.split("::")
    lines, seen = [], set()
    for template in RESEARCH_QUERIES:
        query = template.format(type=resource_type, service=service, name=name)
        found = search(query).get("suggestions") or []
        for item in found[:limit]:
            text = item.get("textExcerptSuggestion") or {}
            url = text.get("link", "")
            if url and url not in seen:
                seen.add(url)
                lines.append(f"{text.get('title', '').strip()} | {url}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("refresh", help="diff every type's registry permissions against describe-type")
    command.add_argument("--describe-dir", type=Path, help="saved describe-type JSON, one <AWS.S.T>.json per type")
    command.add_argument("--type", action="append", dest="types", help="only these types (default: every file)")
    command.add_argument("--write", action="store_true", help="rewrite registry and deploy of the local files")
    command = commands.add_parser("research", help="print the AWS permission pages for a type (read-only)")
    command.add_argument("type", help="for example AWS::BedrockAgentCore::GatewayTarget")
    command.add_argument("--results", type=Path, help="saved search JSON (offline): {query: response}")
    args = parser.parse_args(argv)
    if args.command == "research":
        saved = json.loads(args.results.read_text(encoding="utf-8")) if args.results else None
        lines = research(args.type, search=(lambda query: saved[query]) if saved is not None else _docs_search)
        print("\n".join(lines) or f"no AWS documentation pages found for {args.type}")
        print("Record each page's run-time role actions in blueprints/delivery/iam/manifests/harness-permissions.yaml "
              "run_time_permissions, and deploy-time ones in blueprints/delivery/iam/manifests/deploy-time/, before "
              "the first deploy.")
        return 0 if lines else 1
    drift = refresh(describe_dir=args.describe_dir, write=args.write, types=args.types)
    print("\n".join(drift) or "no drift")
    return 1 if drift and not args.write else 0


if __name__ == "__main__":
    sys.exit(main())
