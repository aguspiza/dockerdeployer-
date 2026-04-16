from __future__ import annotations

import json
import logging
from typing import Any

import yaml

from .config import ServiceConfig
from .ssh import SSHClient, RemoteCommandError

logger = logging.getLogger(__name__)


def merge_compose(
    original: dict[str, Any],
    label_overrides: dict[str, list[str]],
    env_vars: dict[str, str],
    log_driver: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Merge generated labels, env vars, and log driver into a compose dict."""
    import copy
    result = copy.deepcopy(original)

    services = result.get("services", {})
    for svc_name, svc_def in services.items():
        if not isinstance(svc_def, dict):
            continue

        # Merge labels
        if svc_name in label_overrides:
            existing = svc_def.get("labels", [])
            if isinstance(existing, dict):
                existing = [f"{k}={v}" for k, v in existing.items()]
            svc_def["labels"] = existing + label_overrides[svc_name]

        # Merge env vars
        if env_vars:
            existing_env = svc_def.get("environment", {})
            if isinstance(existing_env, list):
                existing_env = dict(e.split("=", 1) if "=" in e else (e, "") for e in existing_env)
            existing_env.update(env_vars)
            svc_def["environment"] = existing_env

        # Merge log driver
        if log_driver and "logging" not in svc_def:
            svc_def["logging"] = log_driver

    return result


class ComposeDeployer:
    def __init__(self, client: SSHClient, config: ServiceConfig):
        self.client = client
        self.config = config

    @property
    def _working_dir(self) -> str:
        return self.config.target["working_dir"]

    @property
    def _compose_path(self) -> str:
        return f"{self._working_dir}/docker-compose.yml"

    @property
    def _env_path(self) -> str:
        return f"{self._working_dir}/.env"

    def upload_stack(self, compose_content: str, env_vars: dict[str, str]) -> None:
        self.client.upload_file(compose_content, self._compose_path)
        logger.info("Uploaded docker-compose.yml to %s", self._compose_path)

        if env_vars:
            env_content = "\n".join(f"{k}={v}" for k, v in env_vars.items()) + "\n"
            self.client.upload_file(env_content, self._env_path)
            logger.info("Uploaded .env to %s", self._env_path)

    def save_state(self) -> dict[str, Any]:
        """Read current image digests for rollback state."""
        state: dict[str, Any] = {"images": {}}
        code, stdout, _ = self.client.run_silent(
            f"cd {self._working_dir} && docker compose images --format json 2>/dev/null"
        )
        if code == 0 and stdout.strip():
            try:
                images_data = json.loads(stdout)
                if isinstance(images_data, list):
                    for item in images_data:
                        svc = item.get("Service", item.get("service", ""))
                        digest = item.get("ID", item.get("id", ""))
                        if svc and digest:
                            state["images"][svc] = digest
            except (json.JSONDecodeError, TypeError):
                pass
        return state

    def pull(self) -> None:
        pull_policy = self.config.deploy.get("pull_policy", "always")
        if pull_policy == "never":
            logger.info("Skipping pull (pull_policy=never)")
            return
        logger.info("Pulling images for %s", self.config.service)
        self.client.run(f"cd {self._working_dir} && docker compose pull", timeout=300)

    def up(self) -> None:
        logger.info("Starting stack %s", self.config.service)
        self.client.run(f"cd {self._working_dir} && docker compose up -d --remove-orphans", timeout=120)

    def down(self) -> None:
        self.client.run(f"cd {self._working_dir} && docker compose down", timeout=60)

    def ps(self) -> str:
        _, stdout, _ = self.client.run_silent(f"cd {self._working_dir} && docker compose ps")
        return stdout

    def logs(self, tail: int = 100) -> str:
        _, stdout, _ = self.client.run_silent(
            f"cd {self._working_dir} && docker compose logs --tail={tail} --no-color"
        )
        return stdout

    def run_hook(self, hook: dict[str, Any]) -> None:
        name = hook.get("name", hook["command"][:40])
        on_failure = hook.get("on_failure", "abort")
        logger.info("Running hook: %s", name)
        code, stdout, stderr = self.client.run_silent(
            f"cd {self._working_dir} && {hook['command']}", timeout=120
        )
        if code != 0:
            msg = f"Hook '{name}' failed (exit {code}): {stderr}"
            if on_failure == "abort":
                raise RemoteCommandError(hook["command"], code, stdout, stderr)
            elif on_failure == "rollback":
                raise _RollbackTrigger(msg)
            else:
                logger.warning(msg)

    def wait_healthy(self, timeout: int = 120) -> bool:
        """Wait until all containers are running/healthy."""
        import time
        deadline = time.time() + timeout
        while time.time() < deadline:
            code, stdout, _ = self.client.run_silent(
                f"cd {self._working_dir} && docker compose ps --format json 2>/dev/null"
            )
            if code == 0 and stdout:
                try:
                    containers = json.loads(stdout) if stdout.startswith("[") else [json.loads(l) for l in stdout.splitlines() if l.strip()]
                    if all(
                        c.get("State", c.get("state", "")) in ("running", "healthy")
                        for c in containers if isinstance(c, dict)
                    ):
                        return True
                except (json.JSONDecodeError, TypeError):
                    pass
            time.sleep(3)
        return False


class _RollbackTrigger(Exception):
    pass
