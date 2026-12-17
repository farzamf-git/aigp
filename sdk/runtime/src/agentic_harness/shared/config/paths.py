"""Project path resolution helpers.

Config values that name files (policy files, asset paths) are most convenient as
paths relative to the project root, but must resolve correctly regardless of the
process's current working directory. :func:`resolve_under` turns a possibly-
relative path into an absolute one anchored at a root. :class:`ProjectPaths`
bundles the common roots an application derives from the location of its config
package.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def resolve_under(root: str | Path, value: str | Path) -> str:
    """Return ``value`` as an absolute path, anchored at ``root`` if relative."""
    value = str(value)
    if os.path.isabs(value):
        return value
    return str(Path(root) / value)


@dataclass(frozen=True)
class ProjectPaths:
    """Common project roots derived from a config directory.

    ``config_root`` is typically ``Path(__file__).resolve().parent`` of an
    application's config package; ``repo_root`` is its parent; ``assets_root``
    defaults to ``repo_root / "assets"``. All three are absolute ``Path``\\s.
    """

    config_root: Path
    repo_root: Path
    assets_root: Path

    @classmethod
    def from_config_dir(
        cls, config_dir: str | Path, *, assets_dirname: str = "assets"
    ) -> ProjectPaths:
        """Derive the roots from a config directory (repo_root = its parent)."""
        config_root = Path(config_dir).resolve()
        repo_root = config_root.parent
        return cls(
            config_root=config_root,
            repo_root=repo_root,
            assets_root=repo_root / assets_dirname,
        )

    def under_repo(self, value: str | Path) -> str:
        """Resolve ``value`` against the repo root (absolute paths pass through)."""
        return resolve_under(self.repo_root, value)
