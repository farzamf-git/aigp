"""Generate frontend metadata from the canonical SDK catalog; no SDK/AWS calls.

Usage: python3 apps/console/web/scripts/generate-platform-catalog.py [--check]
An optional --published-python verifies catalog and API availability in installed
published packages. It must resolve immutable packages, not editable source.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
AUTHORITY = ROOT / "sdk/runtime/src/agentic_harness/core/capabilities.py"
CONTENT = ROOT / "apps/console/web/src/platformCatalog.content.json"
OUTPUT = ROOT / "apps/console/web/src/platformCatalog.generated.json"


def canonical_capabilities(source):
    tree = ast.parse(source)
    declaration = next(
        node for node in tree.body
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name) and node.target.id == "CAPABILITIES"
    )
    entries = []
    for call in declaration.value.elts:
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or call.func.id != "_capability":
            raise ValueError("Canonical declaration contains an unsupported capability expression")
        name, folder = (ast.literal_eval(value) for value in call.args[:2])
        domain = call.args[2].attr.lower()
        options = {item.arg: ast.literal_eval(item.value) for item in call.keywords}
        delivery = domain == "delivery"
        entries.append({
            "name": name, "folder": folder, "domain": domain,
            "distribution": options.get("distribution", "aigp-agentic-harness-delivery"
                                        if delivery else "aigp-agentic-harness"),
            "import_name": options.get("import_name", f"agentic_harness_delivery.{name}"
                                       if delivery else f"agentic_harness.{domain}.{name}"),
            "package_requires": list(options.get("package_requires", ())),
            "profile_requires": list(options.get("profile_requires", ())),
            "integrates_with": list(options.get("integrates_with", ())),
            "required": options.get("required", False),
        })
    if len({entry["name"] for entry in entries}) != len(entries):
        raise ValueError("Canonical catalog contains duplicate names")
    return entries


def validate_coverage(entries, content):
    expected = {entry["name"] for entry in entries} | {"core", "testing"}
    if set(content) != expected:
        raise ValueError(f"Catalog coverage mismatch: missing={sorted(expected-set(content))}; "
                         f"unexpected={sorted(set(content)-expected)}")
    for name, detail in content.items():
        for field in ("title", "summary", "purpose", "console"):
            if not isinstance(detail.get(field), str) or not detail[field].strip():
                raise ValueError(f"{name} needs nonempty {field}")
        for field in ("owns", "excludes", "inputs", "outputs", "seams", "api", "flow"):
            if not detail.get(field) or any(not isinstance(value, str) or not value.strip()
                                            for value in detail[field]):
                raise ValueError(f"{name} needs nonempty {field} values")
    names = {entry["name"] for entry in entries}
    for entry in entries:
        for field in ("package_requires", "profile_requires", "integrates_with"):
            unknown = set(entry[field]) - names
            if unknown:
                raise ValueError(f"{entry['name']} has unknown {field}: {sorted(unknown)}")


def metadata(entries):
    result = []
    for entry in entries:
        prefix = "sdk/delivery/src" if entry["domain"] == "delivery" else "sdk/runtime/src"
        source_path = f"{prefix}/{entry['import_name'].replace('.', '/')}/__init__.py"
        blueprint = f"blueprints/{entry['folder']}/README.md"
        manifest_path = f"blueprints/{entry['folder']}/certification/manifest.json"
        manifest = json.loads((ROOT / manifest_path).read_text())
        if manifest["capability"] != entry["name"] or manifest.get("catalog_ref") != entry["name"]:
            raise ValueError(f"{entry['name']} certification manifest differs from catalog")
        for path in (source_path, blueprint):
            if not (ROOT / path).is_file():
                raise ValueError(f"Missing source authority {path}")
        result.append({
            **entry, "sourcePath": source_path, "blueprintPath": blueprint,
            "certificationPath": manifest_path,
            "declaredProbes": [
                {"id": probe["probe_id"], "title": probe["title"], "phase": probe["phase"]}
                for probe in manifest["probes"]
            ],
            "providerLiveRequirements": manifest.get("provider_live_requirements", []),
        })
    result.extend([
        {"name": "core", "domain": "platform", "distribution": "aigp-agentic-harness",
         "import_name": "agentic_harness.core", "folder": "shared/core",
         "package_requires": [], "profile_requires": [], "integrates_with": [],
         "required": False, "sourcePath": "sdk/runtime/src/agentic_harness/core/__init__.py",
         "blueprintPath": "blueprints/shared/core/README.md", "certificationPath": None,
         "declaredProbes": [], "providerLiveRequirements": []},
        {"name": "testing", "domain": "platform", "distribution": "aigp-agentic-harness-testing",
         "import_name": "agentic_harness_testing", "folder": "testing",
         "package_requires": [], "profile_requires": [], "integrates_with": [],
         "required": False, "sourcePath": "sdk/testing/src/agentic_harness_testing/__init__.py",
         "blueprintPath": "blueprints/testing/README.md", "certificationPath": None,
         "declaredProbes": [], "providerLiveRequirements": []},
    ])
    return {
        "schemaVersion": 1,
        "authority": {"path": str(AUTHORITY.relative_to(ROOT)),
                      "sha256": hashlib.sha256(AUTHORITY.read_bytes()).hexdigest(),
                      "canonicalCapabilityCount": len(entries)},
        "entries": result,
    }


def verify_published(executable, entries, content):
    script = """
import importlib,json
from importlib.metadata import version
from agentic_harness.core.capabilities import CAPABILITIES
payload=json.loads(input())
assert all(version(name)=='0.2.1' for name in ['aigp-agentic-harness','aigp-agentic-harness-delivery','aigp-agentic-harness-testing'])
actual=[item.model_dump(mode='json') for item in CAPABILITIES]
assert actual==payload['entries'], 'Published0.2.1 catalog differs from canonical source'
for name,detail in payload['content'].items():
    entry=next((entry for entry in payload['entries'] if entry['name']==name),None)
    namespace=entry['import_name'] if entry else 'agentic_harness.core' if name=='core' else 'agentic_harness_testing'
    module=importlib.import_module(namespace)
    assert '/site-packages/' in module.__file__, 'Expected immutable installed packages'
    for symbol in detail['api']:
        assert hasattr(module,symbol), (namespace,symbol)
print('Published0.2.1 catalog and public API symbols verified')
"""
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    response = subprocess.run([executable, "-c", script], input=json.dumps({
        "entries": entries, "content": content,
    }), text=True, capture_output=True, env=env, check=True)
    print(response.stdout.strip())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--published-python")
    args = parser.parse_args()
    entries = canonical_capabilities(AUTHORITY.read_text())
    content = json.loads(CONTENT.read_text())
    validate_coverage(entries, content)
    expected = json.dumps(metadata(entries), indent=2) + "\n"
    if args.published_python:
        verify_published(args.published_python, entries, content)
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_text() != expected:
            raise ValueError("Generated platform catalog is stale; rerun this generator")
    else:
        OUTPUT.write_text(expected)
    print(f"Catalog {'checked' if args.check else 'generated'}: {len(entries)} capabilities + Core + Testing")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError):
            print(error.stderr, file=sys.stderr)
        raise SystemExit(1) from error
