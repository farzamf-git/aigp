"""Generate the committed Console OpenAPI contract deterministically."""

from __future__ import annotations

import argparse
import json
import tomllib
from pathlib import Path

from aigp_console_api.main import create_app


def _default_output() -> Path:
    source = Path(__file__).resolve()
    project = source.parents[2]
    metadata = project / "pyproject.toml"
    # Preserve committed-contract generation in an actual source checkout.
    # Installed entry points write to the caller's workspace, never the interpreter.
    if (
        metadata.is_file()
        and (project / "src" / "aigp_console_api" / "openapi.py").resolve() == source
        and tomllib.loads(metadata.read_text(encoding="utf-8")).get("project", {}).get("name")
        == "aigp-console-api"
    ):
        return project / "openapi.json"
    return Path.cwd() / "openapi.json"


DEFAULT_OUTPUT = _default_output()


def render_openapi() -> str:
    return json.dumps(
        create_app().openapi(),
        indent=2,
        sort_keys=True,
    ) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=_default_output())
    arguments = parser.parse_args(argv)
    arguments.output.write_text(render_openapi(), encoding="utf-8")


__all__ = ["DEFAULT_OUTPUT", "main", "render_openapi"]


if __name__ == "__main__":
    main()
