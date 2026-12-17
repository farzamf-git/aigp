"""The environment names a Lambda handler reads, found by following its calls, not only its own module.

np 2026-11-12 (#359): the control bundle outbox read the approved configuration through
``platform_onboarding.load_configuration``, two imports away from its handler, so a check of the handler module's own
``environ[...]`` reads missed that console.yaml did not set it. :func:`reads` starts at the handler function and walks
every top-level function, class and constant it names, through ``from x import y`` (module level or inside a
function), ``module.attr`` and default arguments, within the first-party packages. It collects each ``AIGP_*`` string
literal (``environ[...]``, ``environ.get``, ``os.getenv``, a tuple or dict of names) as a name, and each literal that
ends in ``_`` or opens an f-string or ``+`` concatenation as a prefix (``f"AIGP_X_{field}"``).
Inline handlers (``Code.ZipFile``) are read from the template. Hermetic: it parses source, never imports a handler.
"""
from __future__ import annotations

import ast
import importlib.util
import re
from dataclasses import dataclass, field
from pathlib import Path

NAME = re.compile(r"^AIGP_[A-Z0-9_]+$")
PACKAGES = ("aigp_console_api", "agentic_harness")


@dataclass
class Reads:
    names: dict[str, str] = field(default_factory=dict)  # name -> "<module>:<definition>" that reads it
    prefixes: dict[str, str] = field(default_factory=dict)


def _source(module: str) -> Path | None:
    try:
        spec = importlib.util.find_spec(module)
    except (ImportError, ValueError):  # a name inside a module, not a submodule
        return None
    return Path(spec.origin) if spec and spec.origin and spec.origin.endswith(".py") else None


class _Module:
    def __init__(self, name: str, tree: ast.Module):
        self.name, self.defs, self.imports = name, {}, {}
        for node in tree.body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                self.defs[node.name] = node
            elif isinstance(node, ast.Assign | ast.AnnAssign):
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name) and node.value is not None:
                        self.defs[target.id] = node.value
        self.imports = _imports(tree, name)


def _imports(tree: ast.AST, module: str) -> dict[str, tuple[str, str | None]]:
    """alias -> (module, attribute or None for a module import), for every import under ``tree``."""
    found = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = module.split(".")[: -node.level]
                base = ".".join([*parts, *([node.module] if node.module else [])])
            for alias in node.names:
                found[alias.asname or alias.name] = (base, alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                found[alias.asname or alias.name.split(".")[0]] = (alias.name if alias.asname else
                                                                   alias.name.split(".")[0], None)
    return found


class _Walker:
    def __init__(self):
        self.modules: dict[str, _Module | None] = {}
        self.seen: set[tuple[str, str]] = set()
        self.reads = Reads()

    def module(self, name: str, text: str | None = None) -> _Module | None:
        if name not in self.modules:
            path = None if text is not None else _source(name)
            source = text if text is not None else (path.read_text(encoding="utf-8") if path else None)
            self.modules[name] = _Module(name, ast.parse(source)) if source is not None else None
        return self.modules[name]

    def visit(self, module: str, name: str) -> None:
        if (module, name) in self.seen or module.split(".")[0] not in PACKAGES and module != "<inline>":
            return
        self.seen.add((module, name))
        found = self.module(module)
        if found is None:
            return
        if name in found.defs:
            self.walk(found, found.defs[name], f"{module}:{name}")
        elif name in found.imports:
            self.follow(*found.imports[name])

    def follow(self, module: str, attribute: str | None) -> None:
        if attribute is None:
            return  # a module import: its attributes are followed where they are used
        if self.module(f"{module}.{attribute}") is not None:
            return  # a submodule import: followed through its attributes
        self.visit(module, attribute)

    def walk(self, module: _Module, node: ast.AST, where: str) -> None:
        local = _imports(node, module.name)
        for item in ast.walk(node):
            if isinstance(item, ast.Constant) and isinstance(item.value, str) and NAME.match(item.value):
                (self.reads.prefixes if item.value.endswith("_") else self.reads.names).setdefault(item.value, where)
            elif isinstance(item, ast.JoinedStr) and item.values and isinstance(item.values[0], ast.Constant) \
                    and str(item.values[0].value).startswith("AIGP_"):
                self.reads.prefixes.setdefault(item.values[0].value, where)
            elif isinstance(item, ast.BinOp) and isinstance(item.op, ast.Add) and isinstance(item.left, ast.Constant) \
                    and str(item.left.value).startswith("AIGP_"):
                self.reads.prefixes.setdefault(str(item.left.value), where)
            elif isinstance(item, ast.Name) and isinstance(item.ctx, ast.Load):
                if item.id in local:
                    self.follow(*local[item.id])
                elif item.id in module.defs or item.id in module.imports:
                    self.visit(module.name, item.id)
            elif isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name):
                target = local.get(item.value.id) or module.imports.get(item.value.id)
                if target:  # module.attr, or package.submodule as an imported name
                    base = target[0] if target[1] is None else f"{target[0]}.{target[1]}"
                    if self.module(base) is not None:
                        self.visit(base, item.attr)


def reads(handler: str, *, inline: str | None = None) -> Reads:
    """Every AIGP_* name and prefix ``handler`` ("package.module.function") can read; ``inline`` is a ZipFile body."""
    module, _, function = handler.rpartition(".")
    walker = _Walker()
    if inline is not None:
        module = "<inline>"
        walker.module(module, inline)
    walker.visit(module, function)
    return walker.reads


def _self_check() -> None:
    walker = _Walker()
    walker.module("<inline>", 'import os\nNAMES = ("AIGP_A", "AIGP_B")\nP = "AIGP_P_"\n'
                              'def helper(k):\n    return os.environ[f"AIGP_F_{k}"]\n'
                              'def handler(e, c):\n    return [os.environ.get(n) for n in NAMES], helper(1), P\n'
                              'def unused():\n    return os.environ["AIGP_UNUSED"]\n')
    walker.visit("<inline>", "handler")
    assert set(walker.reads.names) == {"AIGP_A", "AIGP_B"}, walker.reads
    assert set(walker.reads.prefixes) == {"AIGP_P_", "AIGP_F_"}, walker.reads


if __name__ == "__main__":
    _self_check()
