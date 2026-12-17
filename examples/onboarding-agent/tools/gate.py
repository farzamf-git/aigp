"""The one local gate (no hosted CI; owner rule): lint, then every test. Exit non-zero on any failure."""

from __future__ import annotations

import subprocess
import sys

STEPS = (
    ("ruff", ["ruff", "check", "."]),
    ("pytest", ["pytest", "-q"]),
)


def main() -> int:
    for name, command in STEPS:
        print(f"== {name}", flush=True)
        if subprocess.run(command).returncode != 0:
            print(f"gate failed at {name}", file=sys.stderr)
            return 1
    print("gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
