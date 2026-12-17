"""Focused test path configuration for the standalone cache package."""

from __future__ import annotations

import sys
from pathlib import Path

PACKAGE_SRC = Path(__file__).resolve().parents[3] / "blueprints" / "execution" / "cache" / "src"
sys.path.insert(0, str(PACKAGE_SRC))
