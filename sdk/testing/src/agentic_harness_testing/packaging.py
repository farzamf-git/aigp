"""Build and certify the coordinated AIGP distributions from artifacts only."""

from __future__ import annotations

import argparse
import email
import hashlib
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from zipfile import ZipFile

from agentic_harness import CAPABILITIES
from agentic_harness_testing.publication.compatibility import check_public_api_snapshot
from agentic_harness_testing.publication.provenance import resolve_repository_provenance
from agentic_harness_testing.publication.source_fingerprints import (
    distribution_source_fingerprints,
)
from agentic_harness_testing.publication.supply_chain import (
    PublicationBundle,
    artifact_record,
    generate_publication_bundle,
)
from agentic_harness_testing.publication.versioning import (
    check_rendered_release_metadata,
    load_release_version,
)


@dataclass(frozen=True, slots=True)
class DistributionProof:
    """Content and metadata proof for one built wheel and source distribution."""

    distribution: str
    version: str
    wheel: str
    sdist: str
    import_root: str
    wheel_file_count: int
    sdist_file_count: int
    typed: bool
    sdist_rebuilt: bool


@dataclass(frozen=True, slots=True)
class OfflineInstallProof:
    """One dependency-closed installation completed with networking disabled."""

    target: str
    installed_imports: tuple[str, ...]
    passed: bool


@dataclass(frozen=True, slots=True)
class PackagingProof:
    """Complete artifact-only certification result."""

    release_version: str
    distributions: tuple[DistributionProof, ...]
    isolated_imports: tuple[str, ...]
    offline_install_matrix: tuple[OfflineInstallProof, ...]
    public_api_modules: int
    publication_bundle: PublicationBundle
    passed: bool


def _run(*command: str, cwd: Path, env: dict[str, str] | None = None) -> None:
    subprocess.run(command, cwd=cwd, env=env, check=True)


def _metadata(archive: ZipFile) -> email.message.Message:
    metadata_name = next(
        name for name in archive.namelist() if name.endswith(".dist-info/METADATA")
    )
    return email.message_from_bytes(archive.read(metadata_name))


def _wheel_for(output: Path, distribution: str, version: str) -> Path:
    normalized = distribution.replace("-", "_")
    matches = tuple(output.glob(f"{normalized}-{version}-*.whl"))
    if len(matches) != 1:
        raise RuntimeError(f"expected one wheel for {distribution} {version}, found {len(matches)}")
    return matches[0]


def _sdist_for(output: Path, distribution: str, version: str) -> Path:
    normalized = distribution.replace("-", "_")
    matches = tuple(output.glob(f"{normalized}-{version}.tar.gz"))
    if len(matches) != 1:
        raise RuntimeError(f"expected one sdist for {distribution} {version}, found {len(matches)}")
    return matches[0]


def _certify_requirements(
    metadata: email.message.Message,
    *,
    distribution: str,
    version: str,
) -> None:
    requirements = tuple(metadata.get_all("Requires-Dist", ()))
    if distribution.endswith("-delivery") and not any(
        item.startswith(f"aigp-agentic-harness=={version}") for item in requirements
    ):
        raise RuntimeError("delivery artifact does not exactly pin the runtime release")
    if distribution.endswith("-testing"):
        for dependency in (
            f"aigp-agentic-harness=={version}",
            f"aigp-agentic-harness-delivery=={version}",
        ):
            if not any(item.startswith(dependency) for item in requirements):
                raise RuntimeError(f"testing artifact does not exactly pin {dependency}")


def _certify_wheel(
    wheel: Path,
    *,
    distribution: str,
    version: str,
    import_root: str,
) -> tuple[int, bool]:
    with ZipFile(wheel) as archive:
        names = tuple(archive.namelist())
        metadata = _metadata(archive)

    if metadata["Name"] != distribution or metadata["Version"] != version:
        raise RuntimeError(f"{wheel.name} metadata does not match the release topology")
    top_level = {
        name.split("/", 1)[0] for name in names if "/" in name and ".dist-info/" not in name
    }
    if top_level != {import_root}:
        raise RuntimeError(
            f"{wheel.name} contains unexpected top-level packages: {sorted(top_level)}"
        )
    typed = f"{import_root}/py.typed" in names
    if not typed:
        raise RuntimeError(f"{wheel.name} does not contain {import_root}/py.typed")
    if distribution.endswith("-testing") and not any(
        name.startswith(f"{import_root}/schemas/") and name.endswith(".json") for name in names
    ):
        raise RuntimeError(f"{wheel.name} does not contain public certification schemas")
    if distribution.endswith("-testing"):
        catalog_resources = tuple(
            name
            for name in names
            if name.startswith(f"{import_root}/_resources/catalog/") and name.endswith(".json")
        )
        expected_catalog_resources = len(CAPABILITIES)
        if len(catalog_resources) != expected_catalog_resources:
            raise RuntimeError(
                f"{wheel.name} must contain {expected_catalog_resources} canonical "
                "capability manifests, "
                f"found {len(catalog_resources)}"
            )
    if distribution.endswith("-delivery"):
        iam_resource = f"{import_root}/_resources/iam/harness-permissions.yaml"
        if iam_resource not in names:
            raise RuntimeError(f"{wheel.name} does not contain packaged AIGP IAM requirements")
    _certify_requirements(metadata, distribution=distribution, version=version)
    return len(names), typed


def _certify_sdist(
    sdist: Path,
    *,
    distribution: str,
    version: str,
    import_root: str,
) -> int:
    normalized = distribution.replace("-", "_")
    archive_root = f"{normalized}-{version}"
    with tarfile.open(sdist, "r:gz") as archive:
        members = tuple(archive.getmembers())
        names = tuple(member.name for member in members)
        for member in members:
            path = Path(member.name)
            if path.is_absolute() or ".." in path.parts:
                raise RuntimeError(f"{sdist.name} contains an unsafe path: {member.name}")
            if not (member.isfile() or member.isdir()):
                raise RuntimeError(f"{sdist.name} contains a non-regular member: {member.name}")
            if not path.parts or path.parts[0] != archive_root:
                raise RuntimeError(f"{sdist.name} contains content outside {archive_root}")
        relative = {
            Path(name).relative_to(archive_root).as_posix()
            for name in names
            if name != archive_root
        }
        allowed_roots = {
            ".gitignore",
            "PKG-INFO",
            "README.md",
            "LICENSE",
            "NOTICE",
            "hatch_build.py",
            "pyproject.toml",
            "src",
        }
        unexpected = sorted(name for name in relative if name.split("/", 1)[0] not in allowed_roots)
        if unexpected:
            raise RuntimeError(f"{sdist.name} contains unexpected content: {unexpected[:20]}")
        source_prefix = f"src/{import_root}/"
        foreign_source = sorted(
            name
            for name in relative
            if name.startswith("src/") and not name.startswith(source_prefix)
        )
        if foreign_source:
            raise RuntimeError(
                f"{sdist.name} contains foreign source packages: {foreign_source[:20]}"
            )
        required = {
            "PKG-INFO",
            "README.md",
            "pyproject.toml",
            f"src/{import_root}/__init__.py",
            f"src/{import_root}/py.typed",
        }
        missing = sorted(required - relative)
        if missing:
            raise RuntimeError(f"{sdist.name} is missing required content: {missing}")
        if distribution.endswith("-testing") and not any(
            name.startswith(f"src/{import_root}/schemas/") and name.endswith(".json")
            for name in relative
        ):
            raise RuntimeError(f"{sdist.name} does not contain public certification schemas")
        if distribution.endswith("-testing"):
            catalog_resources = tuple(
                name
                for name in relative
                if name.startswith(f"src/{import_root}/_resources/catalog/")
                and name.endswith(".json")
            )
            expected_catalog_resources = len(CAPABILITIES)
            if len(catalog_resources) != expected_catalog_resources:
                raise RuntimeError(
                    f"{sdist.name} must contain {expected_catalog_resources} canonical "
                    "capability manifests, "
                    f"found {len(catalog_resources)}"
                )
        if distribution.endswith("-delivery"):
            iam_resource = f"src/{import_root}/_resources/iam/harness-permissions.yaml"
            if iam_resource not in relative:
                raise RuntimeError(
                    f"{sdist.name} does not contain packaged AIGP IAM requirements"
                )
        metadata_member = archive.extractfile(f"{archive_root}/PKG-INFO")
        if metadata_member is None:
            raise RuntimeError(f"{sdist.name} does not contain readable PKG-INFO")
        metadata = email.message_from_bytes(metadata_member.read())
    if metadata["Name"] != distribution or metadata["Version"] != version:
        raise RuntimeError(f"{sdist.name} metadata does not match the release topology")
    _certify_requirements(metadata, distribution=distribution, version=version)
    return len(names)


def _certify_sdist_rebuild(
    repository_root: Path,
    sdist: Path,
    *,
    distribution: str,
    version: str,
    import_root: str,
) -> None:
    with tempfile.TemporaryDirectory(prefix="agentic-harness-sdist-rebuild-") as temporary:
        output = Path(temporary)
        _run(
            "uv",
            "build",
            str(sdist),
            "--wheel",
            "--no-sources",
            "--out-dir",
            str(output),
            cwd=repository_root,
        )
        rebuilt = _wheel_for(output, distribution, version)
        _certify_wheel(
            rebuilt,
            distribution=distribution,
            version=version,
            import_root=import_root,
        )


def _python(environment: Path) -> Path:
    return environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _create_environment(workspace: Path, name: str) -> tuple[Path, Path]:
    environment = workspace / name
    _run("uv", "venv", "--python", sys.executable, str(environment), cwd=workspace)
    return environment, _python(environment)


def _import_script(
    path: Path,
    *,
    repository_root: Path,
    import_roots: tuple[str, ...],
    release_version: str,
) -> None:
    path.write_text(
        "\n".join(
            (
                "import importlib",
                "from pathlib import Path",
                f"repository = Path({str(repository_root)!r}).resolve()",
                f"roots = {import_roots!r}",
                f"expected_version = {release_version!r}",
                "for name in roots:",
                "    module = importlib.import_module(name)",
                "    origin = Path(module.__file__).resolve()",
                "    assert not origin.is_relative_to(repository), (name, origin)",
                "    assert module.__version__ == expected_version, (name, module.__version__)",
                "from agentic_harness import FULL_PROFILE",
                "assert len(FULL_PROFILE.capabilities) == 27",
                "from agentic_harness.shared.identity import IdentityContext",
                "from agentic_harness.shared.observability import JourneyContext",
                "if 'agentic_harness_delivery' in roots:",
                "    from agentic_harness_delivery.ci import CIProfile",
                "if 'agentic_harness_testing' in roots:",
                "    from agentic_harness_testing import CapabilityManifest",
            )
        )
        + "\n",
        encoding="utf-8",
    )


def _isolated_import_proof(
    repository_root: Path,
    wheels: tuple[Path, ...],
    import_roots: tuple[str, ...],
    release_version: str,
) -> tuple[str, ...]:
    with tempfile.TemporaryDirectory(prefix="agentic-harness-wheel-proof-") as temporary:
        workspace = Path(temporary)
        _, python = _create_environment(workspace, ".venv")
        _run(
            "uv",
            "pip",
            "install",
            "--python",
            str(python),
            "--reinstall",
            *(str(wheel) for wheel in wheels),
            cwd=workspace,
        )
        proof = workspace / "proof.py"
        _import_script(
            proof,
            repository_root=repository_root,
            import_roots=import_roots,
            release_version=release_version,
        )
        environment_variables = dict(os.environ)
        environment_variables.pop("PYTHONPATH", None)
        _run(str(python), str(proof), cwd=workspace, env=environment_variables)
    return import_roots


def _offline_install_proof(
    repository_root: Path,
    output: Path,
    wheels: tuple[Path, ...],
    import_roots: tuple[str, ...],
    release_version: str,
) -> tuple[OfflineInstallProof, ...]:
    """Warm one isolated cache, then prove each dependency chain with networking off."""

    with tempfile.TemporaryDirectory(prefix="agentic-harness-offline-proof-") as temporary:
        workspace = Path(temporary)
        cache = workspace / "uv-cache"
        _, bootstrap_python = _create_environment(workspace, "bootstrap")
        _run(
            "uv",
            "--cache-dir",
            str(cache),
            "pip",
            "install",
            "--python",
            str(bootstrap_python),
            "--find-links",
            str(output),
            *(str(wheel) for wheel in wheels),
            cwd=workspace,
        )

        results: list[OfflineInstallProof] = []
        for index, (wheel, import_root) in enumerate(
            zip(wheels, import_roots, strict=True),
            start=1,
        ):
            _, python = _create_environment(workspace, f"offline-{index}")
            _run(
                "uv",
                "--offline",
                "--cache-dir",
                str(cache),
                "pip",
                "install",
                "--python",
                str(python),
                "--strict",
                "--find-links",
                str(output),
                str(wheel),
                cwd=workspace,
            )
            installed_imports = import_roots[:index]
            proof = workspace / f"offline-{index}.py"
            _import_script(
                proof,
                repository_root=repository_root,
                import_roots=installed_imports,
                release_version=release_version,
            )
            environment_variables = dict(os.environ)
            environment_variables.pop("PYTHONPATH", None)
            _run(str(python), str(proof), cwd=workspace, env=environment_variables)
            results.append(
                OfflineInstallProof(
                    target=import_root,
                    installed_imports=installed_imports,
                    passed=True,
                )
            )
    return tuple(results)


def certify_distributions(
    repository_root: Path,
    output: Path,
) -> PackagingProof:
    """Build, inspect, rebuild, offline-install, and hash every AIGP artifact."""

    repository_root = repository_root.resolve()
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    check_rendered_release_metadata(repository_root)
    topology = tomllib.loads(
        (repository_root / "blueprints/release/package-topology.toml").read_text(encoding="utf-8")
    )
    version_source = repository_root / str(topology["version_source"])
    version = load_release_version(repository_root).value
    prefix = str(topology["distribution_prefix"])
    definitions = topology["distributions"]

    for key in ("runtime", "delivery", "testing"):
        definition = definitions[key]
        distribution = str(definition["name_template"]).format(distribution_prefix=prefix)
        _run(
            "uv",
            "build",
            "--package",
            distribution,
            "--no-sources",
            "--out-dir",
            str(output),
            cwd=repository_root,
        )

    proofs: list[DistributionProof] = []
    wheels: list[Path] = []
    artifacts = []
    imports: list[str] = []
    for key in ("runtime", "delivery", "testing"):
        definition = definitions[key]
        distribution = str(definition["name_template"]).format(distribution_prefix=prefix)
        import_root = str(definition["import_name"])
        wheel = _wheel_for(output, distribution, version)
        sdist = _sdist_for(output, distribution, version)
        wheel_file_count, typed = _certify_wheel(
            wheel,
            distribution=distribution,
            version=version,
            import_root=import_root,
        )
        sdist_file_count = _certify_sdist(
            sdist,
            distribution=distribution,
            version=version,
            import_root=import_root,
        )
        _certify_sdist_rebuild(
            repository_root,
            sdist,
            distribution=distribution,
            version=version,
            import_root=import_root,
        )
        proofs.append(
            DistributionProof(
                distribution=distribution,
                version=version,
                wheel=wheel.name,
                sdist=sdist.name,
                import_root=import_root,
                wheel_file_count=wheel_file_count,
                sdist_file_count=sdist_file_count,
                typed=typed,
                sdist_rebuilt=True,
            )
        )
        artifacts.extend(
            (
                artifact_record(wheel, distribution=distribution, kind="wheel"),
                artifact_record(sdist, distribution=distribution, kind="sdist"),
            )
        )
        wheels.append(wheel)
        imports.append(import_root)

    isolated = _isolated_import_proof(
        repository_root,
        tuple(wheels),
        tuple(imports),
        version,
    )
    offline_matrix = _offline_install_proof(
        repository_root,
        output,
        tuple(wheels),
        tuple(imports),
        version,
    )
    check_public_api_snapshot(repository_root)
    api_path = repository_root / str(topology["public_api_snapshot"])
    publication = generate_publication_bundle(
        output / "publication",
        release_version=version,
        artifacts=tuple(artifacts),
        public_api_sha256=hashlib.sha256(api_path.read_bytes()).hexdigest(),
        version_source_sha256=hashlib.sha256(version_source.read_bytes()).hexdigest(),
        source_provenance=resolve_repository_provenance(repository_root),
        source_fingerprints=distribution_source_fingerprints(repository_root),
    )
    api_snapshot = json.loads(api_path.read_text(encoding="utf-8"))
    return PackagingProof(
        release_version=version,
        distributions=tuple(proofs),
        isolated_imports=isolated,
        offline_install_matrix=offline_matrix,
        public_api_modules=len(api_snapshot["modules"]),
        publication_bundle=publication,
        passed=True,
    )


def main(argv: list[str] | None = None) -> int:
    """Run artifact certification and write a deterministic JSON report."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository-root", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    arguments = parser.parse_args(argv)

    proof = certify_distributions(arguments.repository_root, arguments.output)
    arguments.report.parent.mkdir(parents=True, exist_ok=True)
    arguments.report.write_text(
        json.dumps(asdict(proof), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(arguments.report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
