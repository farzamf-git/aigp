"""Tests for provider-neutral production artifact parity scanning."""

from pathlib import Path

import pytest

from agentic_harness_testing.artifacts.contracts import ArtifactKind, ArtifactParityError
from agentic_harness_testing.artifacts.scanner import ArtifactParityScanner


def _write(root: Path, relative: str, content: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_scanner_discovers_artifacts_and_emits_root_independent_digest(
    tmp_path: Path,
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    for root in (first, second):
        _write(root, "service/main.py", "print('ready')\n")
        _write(
            root,
            "containers/Dockerfile.web",
            """
FROM python:3.12
COPY service/main.py /app/main.py
CMD ["python", "/app/main.py"]
""",
        )
        _write(
            root,
            "infra/buildspec-release.yml",
            """
version: 0.2
phases:
  install:
    commands:
      - python --version
  build:
    commands:
      - |
        python service/main.py
        echo complete
""",
        )
        _write(root, ".venv/vendor/Dockerfile", "FROM scratch\n")

    first_inventory = ArtifactParityScanner(first).scan()
    second_inventory = ArtifactParityScanner(second).scan()

    assert first_inventory.valid
    assert [artifact.path for artifact in first_inventory.artifacts] == [
        "containers/Dockerfile.web",
        "infra/buildspec-release.yml",
    ]
    assert first_inventory.digest == second_inventory.digest
    assert len(first_inventory.digest) == 64
    assert first_inventory.artifacts[0].kind is ArtifactKind.DOCKERFILE
    assert first_inventory.artifacts[0].local_copy_sources == ("service/main.py",)
    assert first_inventory.artifacts[1].phases[1].command_count == 1


def test_docker_final_stage_requires_command_or_explicit_exemption(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "Dockerfile",
        """
FROM python:3.12 AS builder
CMD ["python", "builder.py"]
FROM scratch
COPY --from=builder /bin/tool /bin/tool
""",
    )

    invalid = ArtifactParityScanner(tmp_path).scan()
    assert [finding.code for finding in invalid.artifacts[0].findings] == ["docker-command-missing"]

    exempt = ArtifactParityScanner(
        tmp_path,
        entrypoint_exemptions={"Dockerfile": "build-only verification image"},
    ).scan()
    assert exempt.valid
    assert exempt.artifacts[0].exemption_reason == "build-only verification image"


def test_docker_command_may_be_inherited_from_a_local_stage(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "Dockerfile",
        """
FROM python:3.12 AS runtime
ENTRYPOINT ["python"]
FROM runtime AS production
COPY --from=runtime /usr/bin/python /usr/bin/python
""",
    )

    record = ArtifactParityScanner(tmp_path).scan().artifacts[0]

    assert record.valid
    assert record.command == "ENTRYPOINT"
    assert record.local_copy_sources == ()


def test_docker_copy_validation_handles_json_globs_and_missing_paths(
    tmp_path: Path,
) -> None:
    _write(tmp_path, "src/one.py", "ONE = 1\n")
    _write(
        tmp_path,
        "Dockerfile",
        """
FROM python:3.12
COPY ["src/*.py", "missing.txt", "/app/"]
COPY $DYNAMIC_SOURCE /dynamic/
CMD ["python", "/app/one.py"]
""",
    )

    record = ArtifactParityScanner(tmp_path).scan().artifacts[0]

    assert record.local_copy_sources == ("$DYNAMIC_SOURCE", "missing.txt", "src/*.py")
    assert [(finding.code, finding.line) for finding in record.findings] == [
        ("docker-copy-dynamic", 4),
        ("docker-copy-missing", 3),
    ]


def test_generated_copy_source_is_explicit_evidence_not_a_silent_exemption(
    tmp_path: Path,
) -> None:
    _write(
        tmp_path,
        "containers/Dockerfile.hitl",
        'FROM python:3.12\nCOPY .generated-layer/ /opt/\nCMD ["python"]\n',
    )

    inventory = ArtifactParityScanner(
        tmp_path,
        generated_copy_sources={
            "containers/Dockerfile.hitl": {
                ".generated-layer/": "prepared from a pinned provider artifact before build"
            }
        },
    ).scan()

    assert inventory.valid
    assert inventory.artifacts[0].local_copy_sources == (".generated-layer/",)
    generated = inventory.artifacts[0].generated_copy_sources
    assert tuple(item.source for item in generated) == (".generated-layer/",)
    assert generated[0].reason == "prepared from a pinned provider artifact before build"


@pytest.mark.parametrize(
    ("content", "expected_codes"),
    [
        ("version: 0.2\n", ["buildspec-phases-missing"]),
        ("version: 0.2\nphases: {}\n", ["buildspec-phases-empty"]),
        (
            "phases:\n  build:\n    commands: []\n",
            ["buildspec-commands-empty"],
        ),
        (
            "phases: {} # no phases yet\n",
            ["buildspec-phases-empty"],
        ),
        (
            "phases: # certification phases\n"
            "  build:\n"
            "    commands:\n"
            "      - |\n"
            "        # no executable command\n",
            ["buildspec-commands-empty"],
        ),
        (
            'phases:\n  build:\n    commands: ""\n',
            ["buildspec-commands-empty"],
        ),
        (
            "phases:\n  install:\n    runtime-versions:\n      python: 3.12\n",
            ["buildspec-commands-missing"],
        ),
        (
            "phases:\n  build: echo invalid\n",
            ["buildspec-phase-invalid"],
        ),
    ],
)
def test_buildspec_rejects_missing_or_empty_phase_commands(
    tmp_path: Path,
    content: str,
    expected_codes: list[str],
) -> None:
    _write(tmp_path, "buildspec.yml", content)

    record = ArtifactParityScanner(tmp_path).scan().artifacts[0]

    assert [finding.code for finding in record.findings] == expected_codes


def test_inventory_digest_and_error_report_change_with_artifact_content(
    tmp_path: Path,
) -> None:
    dockerfile = _write(tmp_path, "Dockerfile", "FROM python:3.12\n")
    first = ArtifactParityScanner(tmp_path).scan()

    with pytest.raises(ArtifactParityError, match=r"Dockerfile: docker-command-missing"):
        first.raise_for_errors()

    dockerfile.write_text('FROM python:3.12\nCMD ["python"]\n', encoding="utf-8")
    second = ArtifactParityScanner(tmp_path).scan()

    assert second.valid
    assert first.digest != second.digest
    second.raise_for_errors()


def test_scanner_rejects_invalid_root_and_unsafe_or_empty_exemptions(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="not a directory"):
        ArtifactParityScanner(tmp_path / "missing")
    with pytest.raises(ValueError, match="unsafe"):
        ArtifactParityScanner(
            tmp_path,
            entrypoint_exemptions={"../Dockerfile": "outside root"},
        )
    with pytest.raises(ValueError, match="requires a reason"):
        ArtifactParityScanner(
            tmp_path,
            entrypoint_exemptions={"Dockerfile": "  "},
        )
