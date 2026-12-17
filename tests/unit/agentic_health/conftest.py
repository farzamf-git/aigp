from __future__ import annotations

import sys
from pathlib import Path

HEALTH_SRC = Path(__file__).resolve().parents[3] / "blueprints" / "governance" / "health" / "src"
sys.path.insert(0, str(HEALTH_SRC))
