"""Tests for demo_mode: the hardening mode source and demo-only approval issuing."""

import json

import pytest

from aigp_console_api import demo_mode


@pytest.mark.parametrize("value,expected", [("demo", "demo"), ("production", "production"), ("bogus", "production")])
def test_profile_comes_from_environment_and_unknown_is_production(monkeypatch, value, expected):
    monkeypatch.setenv("AIGP_HARDENING_MODE", value)
    assert demo_mode.hardening_mode() == expected


def test_checkout_without_profile_reads_mode_file(monkeypatch, tmp_path):
    monkeypatch.delenv("AIGP_HARDENING_MODE", raising=False)
    for missing in (tmp_path / "missing.toml", None):
        monkeypatch.setattr(demo_mode, "MODE_FILE", missing)
        with pytest.raises(RuntimeError, match="hardening.toml"):
            demo_mode.hardening_mode()
    (tmp_path / "hardening.toml").write_text('mode = "demo"\n')
    monkeypatch.setattr(demo_mode, "MODE_FILE", tmp_path / "hardening.toml")
    assert demo_mode.hardening_mode() == "demo"


def test_unsigned_approval_issuer_only_in_demo(monkeypatch):
    monkeypatch.setenv("AIGP_HARDENING_MODE", "production")
    with pytest.raises(RuntimeError):
        demo_mode.approval_issuer_factory()
    monkeypatch.setenv("AIGP_HARDENING_MODE", "demo")
    issuer, proof = demo_mode.approval_issuer_factory().issue({"review_ref": "review:1"})
    assert issuer == "issuer:aigp-demo-unsigned"
    assert json.loads(proof)["signature"] is None


def test_worker_accepts_a_demo_approval_only_in_demo_and_only_for_its_decision(monkeypatch):
    decision = {"review_ref": "review:1", "plan_digest": "a" * 64}
    monkeypatch.setenv("AIGP_HARDENING_MODE", "demo")
    issuer, proof = demo_mode.approval_issuer_factory().issue(decision)
    demo_mode.verify_demo_approval(issuer, json.loads(proof), decision)
    with pytest.raises(ValueError):
        demo_mode.verify_demo_approval(issuer, json.loads(proof), {**decision, "plan_digest": "b" * 64})
    with pytest.raises(ValueError):
        demo_mode.verify_demo_approval(issuer, {**json.loads(proof), "digest": "sha256:" + "0" * 64}, decision)
    monkeypatch.setenv("AIGP_HARDENING_MODE", "production")
    with pytest.raises(RuntimeError):
        demo_mode.verify_demo_approval(issuer, json.loads(proof), decision)
