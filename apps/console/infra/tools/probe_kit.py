"""Compatibility entry point: ``probe_kit.py <command>`` (the runbooks, live batch 1) runs use_case_kit.py unchanged.

The tool is use-case agnostic (np.toml [[use_cases]]); this name stays so existing commands keep working.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from use_case_kit import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
