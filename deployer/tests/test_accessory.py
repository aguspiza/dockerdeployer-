import pytest
from deployer.accessory import generate_labels, apply_accessories_to_compose


def test_traefik_labels_basic():
    accessories = {
        "proxy": {
            "enabled": True,
            "type": "traefik",
            "domain": "myapp.example.com",
            "port": 3000,
            "tls": {"enabled": True, "provider": "letsencrypt"},
        }
    }
    labels = generate_labels("myapp", accessories)["__first__"]
    assert "traefik.enable=true" in labels
    assert any("Host(`myapp.example.com`)" in l for l in labels)
    assert any("certresolver=letsencrypt" in l for l in labels)
    assert any("server.port=3000" in l for l in labels)


def test_traefik_middleware_compress():
    accessories = {
        "proxy": {
            "type": "traefik",
            "domain": "myapp.example.com",
            "port": 80,
            "middleware": [{"type": "compress"}],
        }
    }
    labels = generate_labels("myapp", accessories)["__first__"]
    assert any("compress=true" in l for l in labels)
    assert any("middlewares=" in l for l in labels)


def test_prometheus_labels():
    accessories = {
        "monitoring": {
            "enabled": True,
            "type": "prometheus",
            "scrape_path": "/metrics",
            "scrape_port": 9090,
        }
    }
    labels = generate_labels("myapp", accessories)["__first__"]
    assert "prometheus.io/scrape=true" in labels
    assert "prometheus.io/path=/metrics" in labels
    assert "prometheus.io/port=9090" in labels


def test_apply_accessories_injects_labels():
    compose_data = {"services": {"app": {"image": "nginx:latest"}}}
    accessories = {
        "proxy": {
            "type": "traefik",
            "domain": "test.example.com",
            "port": 80,
        }
    }
    result = apply_accessories_to_compose("test", compose_data, accessories)
    labels = result["services"]["app"].get("labels", [])
    assert any("traefik.enable=true" in l for l in labels)


def test_apply_accessories_adds_traefik_network():
    compose_data = {"services": {"app": {"image": "nginx:latest"}}}
    accessories = {"proxy": {"type": "traefik", "domain": "test.example.com", "port": 80}}
    result = apply_accessories_to_compose("test", compose_data, accessories)
    assert "traefik-public" in result.get("networks", {})
    networks = result["services"]["app"].get("networks", [])
    assert "traefik-public" in networks


def test_empty_accessories_no_labels():
    compose_data = {"services": {"app": {"image": "nginx:latest"}}}
    result = apply_accessories_to_compose("test", compose_data, {})
    assert "labels" not in result["services"]["app"]
