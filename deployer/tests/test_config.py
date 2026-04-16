from pathlib import Path
import pytest
import yaml
from deployer.config import load_service_config, ConfigError


@pytest.fixture
def service_dir(tmp_path):
    return tmp_path


def write_files(service_dir, deploy_data, compose_data=None):
    (service_dir / "deploy.yml").write_text(yaml.dump(deploy_data))
    if compose_data is None:
        compose_data = {"services": {"app": {"image": "nginx:latest"}}}
    (service_dir / "docker-compose.yml").write_text(yaml.dump(compose_data))


def test_valid_minimal_config(service_dir):
    write_files(service_dir, {
        "service": "myapp",
        "target": {
            "host": "example.com",
            "user": "deploy",
            "credential": "prod-key",
            "working_dir": "/opt/stacks/myapp",
        },
    })
    cfg = load_service_config(service_dir)
    assert cfg.service == "myapp"
    assert cfg.environment == "prod"


def test_missing_deploy_yml(service_dir):
    (service_dir / "docker-compose.yml").write_text("")
    with pytest.raises(ConfigError, match="deploy.yml not found"):
        load_service_config(service_dir)


def test_missing_compose_file(service_dir):
    (service_dir / "deploy.yml").write_text(yaml.dump({
        "service": "myapp",
        "target": {
            "host": "example.com",
            "user": "deploy",
            "credential": "prod-key",
            "working_dir": "/opt/stacks/myapp",
        },
    }))
    with pytest.raises(ConfigError, match="docker-compose.yml not found"):
        load_service_config(service_dir)


def test_invalid_schema_missing_required(service_dir):
    write_files(service_dir, {"service": "myapp"})  # missing target
    with pytest.raises(ConfigError, match="Invalid deploy.yml"):
        load_service_config(service_dir)


def test_config_with_accessories(service_dir):
    write_files(service_dir, {
        "service": "myapp",
        "target": {
            "host": "example.com",
            "user": "deploy",
            "credential": "prod-key",
            "working_dir": "/opt/stacks/myapp",
        },
        "accessories": {
            "proxy": {
                "enabled": True,
                "type": "traefik",
                "domain": "myapp.example.com",
                "port": 3000,
            },
        },
    })
    cfg = load_service_config(service_dir)
    assert cfg.accessories["proxy"]["domain"] == "myapp.example.com"
