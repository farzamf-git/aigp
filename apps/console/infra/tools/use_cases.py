"""The use cases an environment onboards, as data (DR29 A): np.toml ``[[use_cases]]`` is their one owner.

Every per-use-case value the tools need (the kit checkout, the kit sources, the inference-profile tag, the bundle generator name) is derived here from that list, so a second use case
onboards by adding a record, never by a code edit. ``derive`` fills the environment data once at load time:

- ``kit``: the kit of the ``[approved_configuration] use_case`` (the one record object, so ``kit:`` sources and the
  tests that point it at a fixture read the same place); ``kit[<id>]:`` sources name any other use case's kit;
- ``identity.GroupScopeMappingsJson``: ``[group_scopes]`` only (T8.5b: the Console reads each use case's scopes and
  Try-the-agent target from its registry record; ``[use_case_grants]`` is the seed's grants);
- ``approved_configuration.kit_manifest`` and each named inference-profiles step's ``UseCaseTag``.

A kit checkout is the record's ``kit.local_path`` (a development checkout, relative to this repository) or, without
it, ``build/kits/<id>``, where the live runner doctor clones ``kit.repository`` at ``kit.commit``. Nothing assumes a
sibling checkout. The record schema is the registry's (aigp_console_api.use_case_registry); np.toml
``[[use_cases]]`` is its bootstrap seed (use_case_kit.py seed-use-cases).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from aigp_console_api import use_case_registry as registry

ROOT = Path(__file__).resolve().parents[4]
MANAGED_CHECKOUTS = "build/kits"
KIT_SOURCE = re.compile(r"kit(?:\[(?P<use_case>[a-z][a-z0-9-]{0,31})\])?:(?P<reference>.+)")


class UseCaseError(ValueError):
    """The use-case list or a reference to it is wrong (fail closed)."""


class UseCase(registry.UseCase):
    """The registry's record schema (aigp_console_api.use_case_registry, its one owner) plus the kit checkout."""

    def checkout(self) -> str:
        return self.kit.local_path or f"{MANAGED_CHECKOUTS}/{self.id}"


def records(config: dict) -> tuple[UseCase, ...]:
    """The validated ``[[use_cases]]``; ids and refs are unique."""
    found = tuple(UseCase.model_validate({key: value for key, value in item.items() if key != "kit"}
                                         | {"kit": {key: value for key, value in item["kit"].items()
                                                    if key not in ("dir", "checkout", "use_case")}})
                  for item in config.get("use_cases", ()))
    for field in ("id", "use_case_ref", "application_ref"):
        values = [getattr(item, field) for item in found]
        if len(set(values)) != len(values):
            raise UseCaseError(f"[[use_cases]] {field} values repeat: {values}")
    return found


def find(config: dict, use_case: str) -> dict:
    """The raw record (id or use-case ref); its ``kit`` holds the resolved ``dir`` and ``checkout``."""
    found = [item for item in config.get("use_cases", ()) if use_case in (item["id"], item["use_case_ref"])]
    if len(found) != 1:
        raise UseCaseError(f"{use_case!r} is not one [[use_cases]] record (known: "
                           f"{[item['id'] for item in config.get('use_cases', ())]})")
    return found[0]


def kit_source(source: str) -> tuple[str | None, str] | None:
    """``kit:<ref>`` -> (None, ref) (the default kit), ``kit[<id>]:<ref>`` -> (id, ref); anything else None."""
    match = KIT_SOURCE.fullmatch(source)
    return (match["use_case"], match["reference"]) if match else None


def kit_dir(config: dict, use_case: str | None) -> str:
    """The kit directory (relative to this repository) of a use case, or of the default kit for None."""
    return (config["kit"] if use_case is None else find(config, use_case)["kit"])["dir"]


def derive(config: dict) -> dict:
    """Fill the per-use-case values of one environment's data in place (see the module docstring); fail closed."""
    if "use_cases" not in config:
        return config
    items = records(config)
    if not items:
        raise UseCaseError("[[use_cases]] is empty")
    for item, raw in zip(items, config["use_cases"], strict=True):
        raw["kit"].update(checkout=item.checkout(), dir=f"{item.checkout()}/{item.kit.path}", use_case=item.id)
        if item.inference_profiles_step:
            step = config["stack_steps"][item.inference_profiles_step]
            step["parameters"] = {**step.get("parameters", {}), "UseCaseTag": item.id}
    approved = config.setdefault("approved_configuration", {})
    default = find(config, approved["use_case"])
    config["kit"] = default["kit"]  # the same object: a fixture pointed at config["kit"] moves the default kit too
    approved["kit_manifest"] = f"{default['kit']['dir']}/manifest.yaml"
    # T8.5b: the base persona map only; each use case's scopes, try target and key come from its registry record.
    config.setdefault("identity", {})["GroupScopeMappingsJson"] = json.dumps(config["group_scopes"], separators=(",", ":"))
    return config


def checkouts(config: dict, root: Path = ROOT) -> dict[str, Path]:
    """Every use case's kit checkout by label (repository name), for the tools that read the kit repositories."""
    return {item.kit.label: root / item.checkout() for item in records(config)}
