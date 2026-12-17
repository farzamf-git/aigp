"""Read value-owners.yaml (T9.10): the owner plane and module of each value the Console shows. Read-only; the
Console never writes the registry. A value with no row here is shown as UNKNOWN by the web."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated

import yaml
from fastapi import APIRouter, Depends

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.auth import ConsolePrincipal, resolve_principal

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]

# build_bundle.py ships the registry next to this module for the Lambda, as it ships the tag policy.
_BUNDLED = Path(__file__).resolve().with_name("value-owners.yaml")
VALUE_OWNERS_FILE = _BUNDLED if _BUNDLED.is_file() else Path(__file__).resolve().parents[3] / "infra/config/value-owners.yaml"


class ValueOwner(ImmutableSchema):
    id: str
    plane: str
    module: str | None = None  # the owner file and key; registry rows name none
    what: str


@lru_cache(maxsize=1)
def value_owners(path: Path = VALUE_OWNERS_FILE) -> tuple[ValueOwner, ...]:
    """Every entry and registry row; a missing file or field raises (fail closed)."""
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    rows = []
    for row in [*document["entries"], *document.get("registries", [])]:
        owner = row.get("owner") or {}
        module = " ".join(part for part in (owner.get("path"), owner.get("key")) if part) or None
        rows.append(ValueOwner(id=row["id"], plane=row["plane"], module=module, what=" ".join(row["what"].split())))
    return tuple(rows)


def value_owner_router() -> APIRouter:
    router = APIRouter(tags=["Value owners"])

    @router.get("/v1/value-owners", response_model=list[ValueOwner])
    def list_value_owners(principal: Principal) -> tuple[ValueOwner, ...]:
        # Any signed-in Console persona: the rows name owners, never values. No roles.json action, so the
        # deployed authorization artifact (pinned by the np rehearsal) is unchanged.
        return value_owners()

    return router


__all__ = ["VALUE_OWNERS_FILE", "ValueOwner", "value_owner_router", "value_owners"]
