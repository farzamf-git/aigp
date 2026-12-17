"""The AIGP docs pack and generated code map the assistant answers from, in one content-addressed JSON document.

docs/assistant/pack.toml names the documents (one owner each); the code map is generated here from the repository
(workspace packages, their modules and entry points, and each blueprint's README and BOUNDARIES.md summary). The
Lambda zip has no repository above the package, so build_bundle.py writes the pack beside this module.
"""
from __future__ import annotations

import hashlib
import json
import re
import tomllib
from functools import cache
from pathlib import Path

SCHEMA = "aigp-assistant-pack@1"
BUNDLED = Path(__file__).resolve().with_name("assistant-pack.json")
_PARENTS = Path(__file__).resolve().parents
SOURCE_ROOT = _PARENTS[6] if len(_PARENTS) > 6 else None
MAX_PACK_BYTES = 240_000  # about 60k tokens at 4 bytes per token: well inside a 200k-token context with headroom
SUMMARY_CHARS, OWNS_CHARS = 500, 700


class PackUnavailable(RuntimeError):
    """The docs pack is in neither the Console package nor a source checkout, or it is malformed."""


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _summary(readme: str) -> tuple[str, str]:
    """The H1 title and the first paragraph after it."""
    lines = readme.splitlines()
    title = next((line[2:].strip() for line in lines if line.startswith("# ")), "")
    start = next((index + 1 for index, line in enumerate(lines) if line.startswith("# ")), 0)
    paragraph: list[str] = []
    for line in lines[start:]:
        if not line.strip() or line.startswith(("<!--", "#")):
            if paragraph:
                break
            continue
        paragraph.append(line)
    return title, _clip(" ".join(paragraph), SUMMARY_CHARS)


def _owns(boundaries: str) -> str:
    match = re.search(r"^## Owns\s*$(.*?)(?=^## |\Z)", boundaries, re.M | re.S)
    return _clip(match.group(1), OWNS_CHARS) if match else ""


def _modules(directory: Path) -> list[Path]:
    """Public subpackages and modules, sorted by name."""
    return sorted((item for item in directory.iterdir() if not item.name.startswith("_")
                   and ((item / "__init__.py").is_file() or item.suffix == ".py")), key=lambda item: item.name)


def _package_entry(root: Path, directory: str) -> dict:
    project = tomllib.loads((root / directory / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    lines = [f"Package {project['name']}: {project.get('description', '')}".rstrip(": ")]
    scripts = project.get("scripts", {})
    if scripts:
        lines.append("Entry points: " + ", ".join(f"{name} = {target}" for name, target in sorted(scripts.items())))
    for package in _modules(root / directory / "src"):
        children = _modules(package)
        lines.append(f"Modules of {package.name}: " + ", ".join(child.stem for child in children))
        if package.name == "agentic_harness":  # the runtime SDK's capability namespaces, one level deeper
            lines += [f"  {package.name}.{child.name}: " + ", ".join(item.stem for item in _modules(child))
                      for child in children if child.is_dir()]
    return {"id": f"code:{directory}", "kind": "code", "path": f"{directory}/pyproject.toml", "text": "\n".join(lines)}


def _blueprint_entry(root: Path, directory: Path) -> dict:
    title, summary = _summary((directory / "README.md").read_text(encoding="utf-8"))
    boundaries = directory / "BOUNDARIES.md"
    owns = _owns(boundaries.read_text(encoding="utf-8")) if boundaries.is_file() else ""
    relative = directory.relative_to(root).as_posix()
    text = "\n".join(part for part in (f"{title}: {summary}", f"Owns: {owns}" if owns else "") if part)
    return {"id": f"code:{relative}", "kind": "code", "path": f"{relative}/README.md", "text": text}


def build_pack(root: Path) -> dict:
    """Deterministic: the same repository content gives byte-identical output and the same digest."""
    listed = tomllib.loads((root / "docs/assistant/pack.toml").read_text(encoding="utf-8"))["docs"]
    documents = [{"id": doc_id, "kind": "doc", "path": path, "text": (root / path).read_text(encoding="utf-8")}
                 for doc_id, path in listed.items()]
    members = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["uv"]["workspace"]["members"]
    documents += [_package_entry(root, member) for member in sorted(members)]
    documents += [_blueprint_entry(root, readme.parent) for readme in sorted((root / "blueprints").glob("*/*/README.md"))
                  if (readme.parent / "BOUNDARIES.md").is_file()]
    body = json.dumps(documents, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    pack = {"schema": SCHEMA, "digest": f"sha256:{hashlib.sha256(body.encode()).hexdigest()}", "documents": documents}
    if len(pack_bytes(pack)) > MAX_PACK_BYTES:
        raise PackUnavailable(f"The docs pack exceeds {MAX_PACK_BYTES} bytes; trim pack.toml or the code map")
    return pack


def pack_bytes(pack: dict) -> bytes:
    return (json.dumps(pack, sort_keys=True, ensure_ascii=False, indent=1) + "\n").encode("utf-8")


@cache
def load_pack() -> dict:
    """The bundled pack in Lambda, otherwise one generated from the source checkout; anything else fails closed."""
    if BUNDLED.is_file():
        pack = json.loads(BUNDLED.read_text(encoding="utf-8"))
        body = json.dumps(pack.get("documents"), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        if pack.get("schema") != SCHEMA or pack.get("digest") != f"sha256:{hashlib.sha256(body.encode()).hexdigest()}":
            raise PackUnavailable("The bundled docs pack does not match its digest")
        return pack
    if SOURCE_ROOT is None or not (SOURCE_ROOT / "docs/assistant/pack.toml").is_file():
        raise PackUnavailable("The docs pack is in neither the Console package nor a source checkout; "
                              "rebuild the Lambda bundle with build_bundle.py")
    return build_pack(SOURCE_ROOT)


def render(pack: dict) -> str:
    """The pack as prompt context; the static block before the cache point."""
    parts = [f'<aigp_docs_pack digest="{pack["digest"]}">']
    parts += [f'<document id="{item["id"]}" path="{item["path"]}">\n{item["text"].strip()}\n</document>'
              for item in pack["documents"]]
    return "\n".join([*parts, "</aigp_docs_pack>"])


def write_bundled(target: Path, root: Path) -> str:
    """Write the generated pack into an installed Console package (build_bundle.py); returns its digest."""
    destination = target / "aigp_console_api/aigp_agents" / BUNDLED.name
    if not destination.parent.is_dir() or destination.parent.is_symlink():
        raise ValueError("The installed console package has no aigp_agents module for the docs pack")
    pack = build_pack(root)
    destination.write_bytes(pack_bytes(pack))
    return pack["digest"]
