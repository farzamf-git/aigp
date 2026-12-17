"""One rule for the planes page source digest: build.py writes it into the page, the freshness test recomputes it."""
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
META = "aigp-source-digest"


def source_digest() -> str:
    """SHA-256 over source/*.md and tabs/*.py, each as its relative path, a NUL byte and its bytes, in path order."""
    h = hashlib.sha256()
    for p in sorted([*HERE.glob("source/*.md"), *HERE.glob("tabs/*.py")]):
        h.update(p.relative_to(HERE).as_posix().encode() + b"\0" + p.read_bytes())
    return h.hexdigest()
