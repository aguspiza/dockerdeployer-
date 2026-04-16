from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager
from typing import Generator


class CredentialError(Exception):
    pass


def _name_to_env_var(name: str) -> str:
    return "SSH_KEY_" + name.upper().replace("-", "_").replace(" ", "_")


def resolve_ssh_key(name: str) -> str:
    """Resolve an SSH private key by credential name using the resolution chain."""

    # 1. Environment variable (covers GitHub Actions secrets too)
    env_var = _name_to_env_var(name)
    value = os.environ.get(env_var)
    if value:
        return value

    # 2. HashiCorp Vault
    value = _resolve_from_vault(name)
    if value:
        return value

    # 3. AWS Secrets Manager
    value = _resolve_from_aws(name)
    if value:
        return value

    raise CredentialError(
        f"Credential '{name}' not found. "
        f"Set env var {env_var}, or configure Vault/AWS Secrets Manager."
    )


def resolve_known_hosts(name: str) -> str | None:
    """Resolve a base64-encoded known_hosts file by name."""
    import base64

    env_var = name.upper().replace("-", "_").replace(" ", "_")
    value = os.environ.get(env_var)
    if not value:
        return None
    try:
        return base64.b64decode(value).decode()
    except Exception:
        return value


def credential_exists(name: str) -> bool:
    """Check if a credential can be resolved without exposing its value."""
    env_var = _name_to_env_var(name)
    if os.environ.get(env_var):
        return True
    if _resolve_from_vault(name):
        return True
    if _resolve_from_aws(name):
        return True
    return False


@contextmanager
def temp_ssh_key(name: str) -> Generator[str, None, None]:
    """Write resolved SSH key to a secure tempfile, yield path, then delete."""
    key_content = resolve_ssh_key(name)
    fd, path = tempfile.mkstemp(prefix="dockerdeployer-key-", suffix=".pem")
    try:
        os.chmod(path, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(key_content)
            if not key_content.endswith("\n"):
                f.write("\n")
        yield path
    finally:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass


def _resolve_from_vault(name: str) -> str | None:
    vault_addr = os.environ.get("VAULT_ADDR")
    vault_token = os.environ.get("VAULT_TOKEN")
    if not vault_addr or not vault_token:
        return None
    try:
        import hvac  # type: ignore

        client = hvac.Client(url=vault_addr, token=vault_token)
        secret_path = f"dockerdeployer/{name}"
        response = client.secrets.kv.v2.read_secret_version(path=secret_path)
        return response["data"]["data"].get("value")
    except Exception:
        return None


def _resolve_from_aws(name: str) -> str | None:
    region = os.environ.get("AWS_DEFAULT_REGION") or os.environ.get("AWS_REGION")
    if not region:
        return None
    try:
        import boto3  # type: ignore

        client = boto3.client("secretsmanager", region_name=region)
        response = client.get_secret_value(SecretId=f"dockerdeployer/{name}")
        return response.get("SecretString")
    except Exception:
        return None
