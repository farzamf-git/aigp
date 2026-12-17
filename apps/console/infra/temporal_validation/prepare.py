"""Prepare private certificates and pinned runtime bytes; no native mutations."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path

from certificates import write_material

ROOT = Path(__file__).resolve().parent


def prepare(output: Path, *, issued_at=None):
    output.mkdir(mode=0o700, parents=False, exist_ok=False)
    manifest = json.loads((ROOT / "manifest.json").read_text())
    write_material(output / "material", now=issued_at)
    stage = output / "bundle"
    stage.mkdir(mode=0o700)
    for name in ("proxy.py", "workflow.py", "worker.py", "setup.py", "probe.py", "certificates.py", "manifest.json"):
        shutil.copyfile(ROOT / name, stage / name)
    release = manifest["temporal_cli"]["linux_amd64"]
    raw = urllib.request.urlopen(release["url"], timeout=60).read(100 * 1024 * 1024)
    if hashlib.sha256(raw).hexdigest() != release["sha256"]:
        raise ValueError("Official Temporal release digest differs")
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
        binaries = [item for item in archive.getmembers()
                    if item.isfile() and Path(item.name).name == "temporal"]
        if len(binaries) != 1:
            raise ValueError("Official release has unexpected binary inventory")
        (stage / "temporal").write_bytes(archive.extractfile(binaries[0]).read())
        (stage / "temporal").chmod(0o700)
    requirements = output / "requirements.in"
    requirements.write_text("".join(
        f"{name}=={version}\n" for name, version in manifest["requirements"].items()
    ))
    lock = output / "requirements.lock"
    platform = "x86_64-manylinux_2_17"
    subprocess.run([
        "uv", "pip", "compile", str(requirements), "--python-version", "3.11",
        "--python-platform", platform, "--generate-hashes", "--output-file", str(lock),
    ], check=True, stdout=subprocess.DEVNULL)
    subprocess.run([
        "uv", "pip", "install", "--target", str(stage / "python"),
        "--python-version", "3.11", "--python-platform", platform,
        "--require-hashes", "--only-binary", ":all:", "--requirements", str(lock),
    ], check=True, stdout=subprocess.DEVNULL)
    (stage / "requirements.lock").write_bytes(lock.read_bytes())
    receipt = {
        "validation_id": uuid.uuid4().hex,
        "coverage": manifest["coverage"], "material_directory": str(output / "material"),
        "bundle_directory": str(stage), "requirements_sha256": hashlib.sha256(lock.read_bytes()).hexdigest(),
        "source_manifest_sha256": hashlib.sha256((ROOT / "manifest.json").read_bytes()).hexdigest(),
        "certificate_issue_time": (issued_at or datetime.now(UTC)).isoformat(),
        "certificate_clock_source": "owner-supplied-authoritative-time" if issued_at else "owner-workstation-clock",
    }
    (output / "prepared.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return receipt


def bundle(output: Path, references, *, region: str):
    if not isinstance(region, str) or re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d+", region) is None:
        raise ValueError("An exact deployment region is required")
    prepared = json.loads((output / "prepared.json").read_text())
    required = set(item.name for item in (output / "material").iterdir())
    if set(references) != required or any(
        set(value) != {"secret_arn", "version_id"} for value in references.values()
    ):
        raise ValueError("Exact immutable validation secret references are required")
    if any(
        not isinstance(value["secret_arn"], str)
        or not value["secret_arn"].startswith(f"arn:aws:secretsmanager:{region}:")
        for value in references.values()
    ):
        raise ValueError("Validation material differs from the selected deployment region")
    stage = output / "bundle"
    (stage / "host_config.json").write_text(json.dumps({
        "region": region, "validation_id": prepared["validation_id"], "material_refs": references,
    }, sort_keys=True))
    path = output / "runtime.tar.gz"
    if path.exists():
        raise ValueError("Prepared validation bundle must not be overwritten")
    with tarfile.open(path, "w:gz") as archive:
        for source in sorted(stage.rglob("*")):
            if source.is_symlink():
                raise ValueError("Validation bundle cannot contain symlinks")
            archive.add(source, arcname=str(source.relative_to(stage)), recursive=False)
    path.chmod(0o600)
    prepared.update({
        "bundle_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "bundle_file": str(path),
        "key": "approved-validation/temporal/" + hashlib.sha256(path.read_bytes()).hexdigest() + ".tar.gz",
    })
    (output / "prepared.json").write_text(json.dumps(prepared, indent=2) + "\n")
    return prepared


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--references", type=Path)
    parser.add_argument("--region", default=os.environ.get("AIGP_VALIDATION_AWS_REGION"))
    parser.add_argument("--issued-at", type=datetime.fromisoformat,
                        help="Timezone-aware authoritative AWS issue time for a skewed owner workstation")
    args = parser.parse_args()
    if args.references and not args.region:
        parser.error("--references requires an exact --region")
    receipt = (
        bundle(args.output, json.loads(args.references.read_text()), region=args.region)
        if args.references else prepare(args.output, issued_at=args.issued_at)
    )
    print(json.dumps({key: value for key, value in receipt.items()
                      if key in {"validation_id", "coverage", "bundle_sha256", "key"}}))


if __name__ == "__main__":
    main()
