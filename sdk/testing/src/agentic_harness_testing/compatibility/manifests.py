"""Non-destructive reader for current live-validation manifests."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def read_legacy_manifest(path: Path) -> dict[str, Any]:
    """Read and validate the minimum legacy manifest envelope.

    The source file is never modified. Schema migration will be added as a
    derived-artifact operation in a later PR.
    """

    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ValueError("legacy manifest must be a JSON object")
    if str(raw.get("schema_version")) != "1":
        raise ValueError("unsupported legacy manifest schema")
    for required in ("run_id", "profile", "steps"):
        if required not in raw:
            raise ValueError(f"legacy manifest is missing {required}")
    if not isinstance(raw["steps"], Mapping):
        raise ValueError("legacy manifest steps must be an object")
    return dict(raw)
