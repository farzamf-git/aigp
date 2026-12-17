"""Contract generation stays writable when the Console is installed as a wheel."""

from pathlib import Path
from unittest.mock import patch

from aigp_console_api import openapi


def test_source_checkout_keeps_committed_contract_destination():
    expected = Path(openapi.__file__).resolve().parents[2] / "openapi.json"
    assert openapi._default_output() == expected


def test_installed_module_defaults_to_caller_workspace(tmp_path, monkeypatch):
    installed = tmp_path / "read-only-environment/lib/python3.12/site-packages/aigp_console_api/openapi.py"
    caller = tmp_path / "caller"
    caller.mkdir()
    monkeypatch.setattr(openapi, "__file__", str(installed))
    monkeypatch.chdir(caller)
    with patch.object(openapi, "render_openapi", return_value='{"openapi":"3.1.0"}\n'):
        openapi.main([])
    assert (caller / "openapi.json").read_text() == '{"openapi":"3.1.0"}\n'
    assert not (tmp_path / "read-only-environment").exists()


def test_explicit_output_is_respected_without_modifying_package(tmp_path):
    output = tmp_path / "reviewed-contract.json"
    with patch.object(openapi, "render_openapi", return_value="controlled\n"):
        openapi.main(["--output", str(output)])
    assert output.read_text() == "controlled\n"


def test_unrelated_pyproject_cannot_redirect_installed_generation(tmp_path, monkeypatch):
    package = tmp_path / "environment/lib/python3.12/site-packages/aigp_console_api/openapi.py"
    project = package.parents[2]
    project.mkdir(parents=True)
    (project / "pyproject.toml").write_text('[project]\nname="aigp-console-api"\n')
    caller = tmp_path / "caller"
    caller.mkdir()
    monkeypatch.setattr(openapi, "__file__", str(package))
    monkeypatch.chdir(caller)
    assert openapi._default_output() == caller / "openapi.json"
