from __future__ import annotations

import sys
from pathlib import Path

RUNTIME_SRC = Path(__file__).resolve().parents[3] / "blueprints" / "execution" / "runtime" / "src"
sys.path.insert(0, str(RUNTIME_SRC))
