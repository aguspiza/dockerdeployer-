from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
import jsonschema

DEPLOY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["service", "target"],
    "additionalProperties": False,
    "properties": {
        "service": {"type": "string", "minLength": 1},
        "environment": {"type": "string", "default": "prod"},
        "target": {
            "type": "object",
            "required": ["host", "user", "credential", "working_dir"],
            "additionalProperties": False,
            "properties": {
                "host": {"type": "string"},
                "port": {"type": "integer", "default": 22},
                "user": {"type": "string"},
                "credential": {"type": "string"},
                "working_dir": {"type": "string"},
            },
        },
        "targets": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["host", "credential"],
                "properties": {
                    "host": {"type": "string"},
                    "port": {"type": "integer", "default": 22},
                    "user": {"type": "string"},
                    "credential": {"type": "string"},
                    "working_dir": {"type": "string"},
                },
            },
        },
        "strategy": {
            "type": "string",
            "enum": ["rolling", "parallel"],
            "default": "rolling",
        },
        "accessories": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "proxy": {
                    "type": "object",
                    "properties": {
                        "enabled": {"type": "boolean", "default": True},
                        "type": {"type": "string", "enum": ["traefik", "nginx", "caddy"], "default": "traefik"},
                        "domain": {"type": "string"},
                        "port": {"type": "integer"},
                        "tls": {
                            "type": "object",
                            "properties": {
                                "enabled": {"type": "boolean", "default": True},
                                "provider": {"type": "string", "enum": ["letsencrypt", "self-signed", "manual"], "default": "letsencrypt"},
                                "email": {"type": "string"},
                            },
                        },
                        "middleware": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "required": ["type"],
                                "properties": {
                                    "type": {"type": "string"},
                                    "requests": {"type": "integer"},
                                    "period": {"type": "string"},
                                    "users_secret": {"type": "string"},
                                },
                            },
                        },
                    },
                },
                "monitoring": {
                    "type": "object",
                    "properties": {
                        "enabled": {"type": "boolean", "default": True},
                        "type": {"type": "string", "enum": ["prometheus"], "default": "prometheus"},
                        "scrape_path": {"type": "string", "default": "/metrics"},
                        "scrape_port": {"type": "integer"},
                        "scrape_interval": {"type": "string", "default": "15s"},
                        "labels": {"type": "object", "additionalProperties": {"type": "string"}},
                    },
                },
                "logging": {
                    "type": "object",
                    "properties": {
                        "enabled": {"type": "boolean", "default": True},
                        "type": {"type": "string", "enum": ["loki", "cloudwatch", "datadog", "stdout"], "default": "loki"},
                        "labels": {"type": "object", "additionalProperties": {"type": "string"}},
                    },
                },
                "healthcheck": {
                    "type": "object",
                    "properties": {
                        "enabled": {"type": "boolean", "default": True},
                        "path": {"type": "string", "default": "/health"},
                        "interval": {"type": "string", "default": "30s"},
                        "timeout": {"type": "string", "default": "5s"},
                        "retries": {"type": "integer", "default": 3},
                        "on_failure": {"type": "string", "enum": ["rollback", "notify", "ignore"], "default": "notify"},
                    },
                },
            },
        },
        "deploy": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "strategy": {"type": "string", "enum": ["recreate", "rolling", "blue-green"], "default": "recreate"},
                "pull_policy": {"type": "string", "enum": ["always", "if-not-present", "never"], "default": "always"},
                "timeout": {"type": "integer", "default": 300},
                "pre_hooks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["command"],
                        "properties": {
                            "name": {"type": "string"},
                            "command": {"type": "string"},
                            "on_failure": {"type": "string", "enum": ["abort", "warn", "ignore"], "default": "abort"},
                        },
                    },
                },
                "post_hooks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["command"],
                        "properties": {
                            "name": {"type": "string"},
                            "command": {"type": "string"},
                            "on_failure": {"type": "string", "enum": ["rollback", "warn", "ignore"], "default": "rollback"},
                        },
                    },
                },
                "rollback": {
                    "type": "object",
                    "properties": {
                        "enabled": {"type": "boolean", "default": True},
                        "keep_versions": {"type": "integer", "default": 3},
                    },
                },
            },
        },
        "notify": {
            "type": "object",
            "properties": {
                "on": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["success", "failure", "rollback"]},
                    "default": ["failure"],
                },
                "slack": {
                    "type": "object",
                    "required": ["webhook_secret"],
                    "properties": {"webhook_secret": {"type": "string"}},
                },
                "email": {
                    "type": "object",
                    "properties": {
                        "to": {"type": "array", "items": {"type": "string"}},
                        "smtp_secret": {"type": "string"},
                    },
                },
            },
        },
    },
}


class ConfigError(Exception):
    pass


class ServiceConfig:
    def __init__(self, data: dict[str, Any], service_dir: Path):
        self.data = data
        self.service_dir = service_dir

    @property
    def service(self) -> str:
        return self.data["service"]

    @property
    def environment(self) -> str:
        return self.data.get("environment", "prod")

    @property
    def target(self) -> dict[str, Any]:
        return self.data["target"]

    @property
    def targets(self) -> list[dict[str, Any]]:
        if "targets" in self.data:
            return self.data["targets"]
        return [self.target]

    @property
    def accessories(self) -> dict[str, Any]:
        return self.data.get("accessories", {})

    @property
    def deploy(self) -> dict[str, Any]:
        return self.data.get("deploy", {})

    @property
    def notify(self) -> dict[str, Any]:
        return self.data.get("notify", {})

    @property
    def compose_file(self) -> Path:
        return self.service_dir / "docker-compose.yml"

    @property
    def deploy_file(self) -> Path:
        return self.service_dir / "deploy.yml"


def load_service_config(service_dir: Path) -> ServiceConfig:
    deploy_file = service_dir / "deploy.yml"
    if not deploy_file.exists():
        raise ConfigError(f"deploy.yml not found in {service_dir}")

    with open(deploy_file) as f:
        data = yaml.safe_load(f)

    if data is None:
        raise ConfigError(f"{deploy_file} is empty")

    try:
        jsonschema.validate(data, DEPLOY_SCHEMA)
    except jsonschema.ValidationError as e:
        raise ConfigError(f"Invalid deploy.yml: {e.message} (path: {' -> '.join(str(p) for p in e.absolute_path)})") from e

    compose_file = service_dir / "docker-compose.yml"
    if not compose_file.exists():
        raise ConfigError(f"docker-compose.yml not found in {service_dir}")

    return ServiceConfig(data, service_dir)


def load_environment_vars(env_name: str, environments_dir: Path) -> dict[str, str]:
    env_file = environments_dir / f"{env_name}.yml"
    if not env_file.exists():
        return {}

    with open(env_file) as f:
        data = yaml.safe_load(f) or {}

    variables = data.get("variables", {})
    resolved: dict[str, str] = {}
    for key, value in variables.items():
        if isinstance(value, str) and value.startswith("${") and value.endswith("}"):
            env_key = value[2:-1]
            resolved[key] = os.environ.get(env_key, "")
        else:
            resolved[key] = str(value)
    return resolved
