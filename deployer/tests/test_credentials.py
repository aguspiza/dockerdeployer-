import os
import pytest
from deployer.credentials import resolve_ssh_key, credential_exists, CredentialError


def test_resolve_from_env_var(monkeypatch):
    monkeypatch.setenv("SSH_KEY_PROD_KEY", "FAKE_KEY_CONTENT")
    assert resolve_ssh_key("prod-key") == "FAKE_KEY_CONTENT"


def test_credential_exists_true(monkeypatch):
    monkeypatch.setenv("SSH_KEY_MY_KEY", "some-value")
    assert credential_exists("my-key") is True


def test_credential_not_found_raises(monkeypatch):
    monkeypatch.delenv("SSH_KEY_NONEXISTENT", raising=False)
    monkeypatch.delenv("VAULT_ADDR", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    with pytest.raises(CredentialError, match="Credential 'nonexistent' not found"):
        resolve_ssh_key("nonexistent")


def test_name_with_hyphens(monkeypatch):
    monkeypatch.setenv("SSH_KEY_MY_PROD_KEY", "secret")
    assert resolve_ssh_key("my-prod-key") == "secret"
