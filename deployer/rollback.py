from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from .ssh import SSHClient

logger = logging.getLogger(__name__)

STATE_FILE = ".deployer-state.json"
STATE_HISTORY_FILE = ".deployer-state-history.json"


class RollbackError(Exception):
    pass


def save_state(
    client: SSHClient,
    working_dir: str,
    service_name: str,
    git_sha: str,
    current_images: dict[str, str],
    keep_versions: int = 3,
) -> None:
    """Save current deployment state for potential rollback."""
    state = {
        "service": service_name,
        "deployed_at": datetime.now(timezone.utc).isoformat(),
        "git_sha": git_sha,
        "images": current_images,
    }

    state_path = f"{working_dir}/{STATE_FILE}"
    history_path = f"{working_dir}/{STATE_HISTORY_FILE}"

    # Read existing history
    history: list[dict[str, Any]] = []
    code, content, _ = client.run_silent(f"cat {history_path} 2>/dev/null")
    if code == 0 and content.strip():
        try:
            history = json.loads(content)
        except json.JSONDecodeError:
            history = []

    # Prepend new state and keep ring buffer
    history.insert(0, state)
    history = history[:keep_versions]

    client.upload_file(json.dumps(state, indent=2), state_path)
    client.upload_file(json.dumps(history, indent=2), history_path)
    logger.debug("Saved deployment state for %s (git_sha=%s)", service_name, git_sha)


def load_previous_state(client: SSHClient, working_dir: str, version_index: int = 1) -> dict[str, Any] | None:
    """Load a previous state. version_index=1 means one deploy ago."""
    history_path = f"{working_dir}/{STATE_HISTORY_FILE}"
    code, content, _ = client.run_silent(f"cat {history_path} 2>/dev/null")
    if code != 0 or not content.strip():
        return None
    try:
        history = json.loads(content)
        if len(history) > version_index:
            return history[version_index]
    except (json.JSONDecodeError, IndexError):
        pass
    return None


def rollback_to_state(
    client: SSHClient,
    working_dir: str,
    state: dict[str, Any],
) -> None:
    """Repin images to their digest and redeploy the stack."""
    images = state.get("images", {})
    if not images:
        raise RollbackError("No image digests in rollback state — cannot rollback")

    # Read current compose file
    compose_path = f"{working_dir}/docker-compose.yml"
    code, compose_content, _ = client.run_silent(f"cat {compose_path}")
    if code != 0:
        raise RollbackError(f"Cannot read {compose_path}")

    compose_data = yaml.safe_load(compose_content)
    services = compose_data.get("services", {})

    # Pin each service to its saved digest
    for svc_name, svc_def in services.items():
        if svc_name in images and isinstance(svc_def, dict):
            svc_def["image"] = images[svc_name]
            logger.info("Pinning %s to %s", svc_name, images[svc_name])

    rollback_compose = yaml.dump(compose_data, default_flow_style=False)
    rollback_path = f"{working_dir}/docker-compose.rollback.yml"
    client.upload_file(rollback_compose, rollback_path)

    client.run(
        f"cd {working_dir} && docker compose -f docker-compose.rollback.yml up -d --remove-orphans",
        timeout=120,
    )
    logger.info("Rollback to git_sha=%s complete", state.get("git_sha", "unknown"))


def get_rollback_versions(client: SSHClient, working_dir: str) -> list[dict[str, Any]]:
    """List available rollback versions with metadata."""
    history_path = f"{working_dir}/{STATE_HISTORY_FILE}"
    code, content, _ = client.run_silent(f"cat {history_path} 2>/dev/null")
    if code != 0 or not content.strip():
        return []
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        return []
