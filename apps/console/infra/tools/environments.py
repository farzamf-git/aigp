"""Environment data files (plan X-2): ``apps/console/infra/config/<name>.toml`` is environment ``<name>``.

The known environments are the files present there (``example.toml`` is the template a new user copies, never an
environment). The file name is the environment name's one owner: the loader sets ``environment`` and replaces
``{environment}`` in every key and string value with it, so stack, role and resource names (``aigp-{environment}-...``),
the SSM prefix and the ``aigp:environment`` tag derive from the name; nothing in code names an environment.

A file with ``base = "<other>"`` inherits that environment's tables and overrides them (one level). It must set every
value ``example.toml`` sets, so no account-specific value of the base (account, Region, pool origin, keys, bucket,
users, approver, hub file) reaches a new account by accident (fail closed). The base's ``BASE_ONLY`` tables are never
inherited: its edition overrides (np runs ENFORCE) would block a new Gateway, which starts from
production/hardening.toml's edition. Stdlib only; no AWS call.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[1] / "config"
EXAMPLE = CONFIG / "example.toml"
PLACEHOLDER = "{environment}"
# Short lower-case letters and digits: the name goes into IAM role, S3 bucket, policy engine (underscores) and
# Cognito client names, so no hyphen, underscore or upper case.
NAME = re.compile(r"[a-z][a-z0-9]{1,7}")
# Tables a base keeps to itself; a new environment may set its own.
BASE_ONLY = ("edition_overrides",)


def known() -> dict[str, Path]:
    """Every environment: the data files in the config folder, by name."""
    return {path.stem: path for path in sorted(CONFIG.glob("*.toml")) if path != EXAMPLE}


def leaves(table: dict, prefix: str = "") -> set[str]:
    """The dotted paths of every non-table value of ``table``."""
    found = set()
    for key, value in table.items():
        path = f"{prefix}{key}"
        found |= leaves(value, f"{path}.") if isinstance(value, dict) else {path}
    return found


def merged(base: dict, override: dict) -> dict:
    """``base`` with ``override`` on top: tables merge key by key, any other value (an array too) is replaced."""
    out = dict(base)
    for key, value in override.items():
        out[key] = merged(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def named(value, name: str):
    """``value`` with ``{environment}`` replaced by ``name`` in every key and string."""
    if isinstance(value, dict):
        return {named(key, name): named(item, name) for key, item in value.items()}
    if isinstance(value, list):
        return [named(item, name) for item in value]
    return value.replace(PLACEHOLDER, name) if isinstance(value, str) else value


def load(name: str, path: Path | None = None) -> dict:
    """Environment ``name``'s data (from ``path`` if given, else its file), its base merged and its names derived;
    an unknown name, a bad name, a missing required value or a file that names itself fails closed."""
    files = known()
    if path is None:
        if name not in files:
            raise ValueError(f"Unknown environment {name!r}; known: {sorted(files)} (copy "
                             f"apps/console/infra/config/example.toml to {name}.toml)")
        path = files[name]
    if not NAME.fullmatch(name):
        raise ValueError(f"Environment name {name!r} must match {NAME.pattern} (it goes into AWS resource names)")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    if "environment" in data:
        raise ValueError(f"{path.name} must not set environment: the file name is the environment name")
    base = data.pop("base", None)
    if base is not None:
        if base == name or base not in files:
            raise ValueError(f"{path.name}: base {base!r} is not another known environment {sorted(set(files) - {name})}")
        missing = sorted(leaves(tomllib.loads(EXAMPLE.read_text(encoding="utf-8"))) - {"base"} - leaves(data))
        if missing:
            raise ValueError(f"{path.name} inherits {base!r} but does not set {missing}; example.toml lists every "
                             "value a new environment sets")
        parent = tomllib.loads(files[base].read_text(encoding="utf-8"))
        if "base" in parent or "environment" in parent:
            raise ValueError(f"{path.name}: base {base!r} must be a complete environment file (one level)")
        data = merged({key: value for key, value in parent.items() if key not in BASE_ONLY}, data)
    return {**named(data, name), "environment": name}
