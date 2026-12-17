"""Installed and source archives retain the project's explicit Apache license."""

from __future__ import annotations

import email
import hashlib
import subprocess
import tarfile
from pathlib import Path
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[2]
LICENSE_SHA256 = "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"
NOTICE_SHA256 = "9c82b8726d669795a3a3b21b0a0893dc8f459f98cec2a128ca42c4ff9d151d8d"
PROJECTS = (
    ("aigp_agentic_harness", ROOT / "sdk/runtime"),
    ("aigp_agentic_harness_delivery", ROOT / "sdk/delivery"),
    ("aigp_agentic_harness_testing", ROOT / "sdk/testing"),
    ("aigp_console_api", ROOT / "apps/console/api"),
)


@pytest.fixture(scope="module")
def distributions(tmp_path_factory):
    output = tmp_path_factory.mktemp("licensed-distributions")
    subprocess.run(
        ["uv", "build", "--all-packages", "--no-sources", "--out-dir", str(output)],
        cwd=ROOT, check=True, capture_output=True, text=True,
    )
    return output


@pytest.mark.parametrize("distribution,project", PROJECTS)
def test_wheel_and_standalone_sdist_preserve_exact_license(distributions, distribution, project):
    license_bytes = (project / "LICENSE").read_bytes()
    assert hashlib.sha256(license_bytes).hexdigest() == LICENSE_SHA256
    notice_bytes = (project / "NOTICE").read_bytes()
    assert hashlib.sha256(notice_bytes).hexdigest() == NOTICE_SHA256
    wheels = list(distributions.glob(distribution + "-*.whl"))
    sources = list(distributions.glob(distribution + "-*.tar.gz"))
    assert len(wheels) == len(sources) == 1
    with ZipFile(wheels[0]) as wheel:
        files = wheel.namelist()
        metadata = email.message_from_bytes(wheel.read(next(
            name for name in files if name.endswith(".dist-info/METADATA")
        )))
        assert metadata["License-Expression"] == "Apache-2.0"
        assert set(metadata.get_all("License-File")) == {"LICENSE", "NOTICE"}
        licenses = [name for name in files if name.endswith(".dist-info/licenses/LICENSE")]
        assert len(licenses) == 1
        assert wheel.read(licenses[0]) == license_bytes
        notices = [name for name in files if name.endswith(".dist-info/licenses/NOTICE")]
        assert len(notices) == 1 and wheel.read(notices[0]) == notice_bytes
    with tarfile.open(sources[0]) as source:
        base = sources[0].name.removesuffix(".tar.gz")
        archived_license = source.extractfile(base + "/LICENSE")
        archived_notice = source.extractfile(base + "/NOTICE")
        archived_metadata = source.extractfile(base + "/PKG-INFO")
        assert archived_license is not None and archived_notice is not None
        assert archived_metadata is not None
        assert archived_license.read() == license_bytes
        assert archived_notice.read() == notice_bytes
        metadata = email.message_from_bytes(archived_metadata.read())
        assert metadata["License-Expression"] == "Apache-2.0"
        assert set(metadata.get_all("License-File")) == {"LICENSE", "NOTICE"}
