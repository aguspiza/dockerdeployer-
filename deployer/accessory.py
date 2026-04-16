from __future__ import annotations

from typing import Any


def generate_labels(service_name: str, accessories: dict[str, Any]) -> dict[str, list[str]]:
    """
    Translate accessories config into Docker Compose labels per service.
    Returns {compose_service_name: [label, ...]} for the first (or only) service.
    The first service in the compose file is assumed to be the main app service.
    """
    labels: list[str] = []

    proxy = accessories.get("proxy", {})
    if proxy.get("enabled", True) and proxy:
        labels.extend(_proxy_labels(service_name, proxy))

    monitoring = accessories.get("monitoring", {})
    if monitoring.get("enabled", True) and monitoring:
        labels.extend(_monitoring_labels(monitoring))

    logging_cfg = accessories.get("logging", {})
    if logging_cfg.get("enabled", True) and logging_cfg:
        labels.extend(_logging_labels(logging_cfg))

    return {"__first__": labels} if labels else {}


def _proxy_labels(service_name: str, proxy: dict[str, Any]) -> list[str]:
    proxy_type = proxy.get("type", "traefik")
    if proxy_type == "traefik":
        return _traefik_labels(service_name, proxy)
    elif proxy_type == "nginx":
        return _nginx_proxy_labels(proxy)
    return []


def _traefik_labels(service_name: str, proxy: dict[str, Any]) -> list[str]:
    labels = ["traefik.enable=true"]
    domain = proxy.get("domain", "")
    port = proxy.get("port")
    tls = proxy.get("tls", {})
    middlewares: list[str] = []

    router = service_name
    labels.append(f"traefik.http.routers.{router}.rule=Host(`{domain}`)")

    if tls.get("enabled", True):
        labels.append(f"traefik.http.routers.{router}.entrypoints=websecure")
        provider = tls.get("provider", "letsencrypt")
        if provider == "letsencrypt":
            labels.append(f"traefik.http.routers.{router}.tls.certresolver=letsencrypt")
        else:
            labels.append(f"traefik.http.routers.{router}.tls=true")
        # HTTP → HTTPS redirect via a separate plaintext router
        labels.append(f"traefik.http.routers.{router}-http.rule=Host(`{domain}`)")
        labels.append(f"traefik.http.routers.{router}-http.entrypoints=web")
        labels.append(f"traefik.http.routers.{router}-http.middlewares={router}-redirect-https")
        labels.append(f"traefik.http.middlewares.{router}-redirect-https.redirectscheme.scheme=https")
    else:
        labels.append(f"traefik.http.routers.{router}.entrypoints=web")

    if port:
        labels.append(f"traefik.http.services.{router}.loadbalancer.server.port={port}")

    for mw in proxy.get("middleware", []):
        mw_type = mw.get("type", "")
        mw_name = f"{router}-{mw_type.replace('-', '')}"

        if mw_type == "compress":
            labels.append(f"traefik.http.middlewares.{mw_name}.compress=true")
            middlewares.append(mw_name)

        elif mw_type == "rate-limit":
            req = mw.get("requests", 100)
            period = mw.get("period", "1m")
            labels.append(f"traefik.http.middlewares.{mw_name}.ratelimit.average={req}")
            labels.append(f"traefik.http.middlewares.{mw_name}.ratelimit.period={period}")
            middlewares.append(mw_name)

        elif mw_type == "basic-auth":
            users_secret = mw.get("users_secret", "")
            labels.append(f"traefik.http.middlewares.{mw_name}.basicauth.usersfile=/run/secrets/{users_secret}")
            middlewares.append(mw_name)

        elif mw_type == "redirect-to-https":
            pass  # Already handled above via tls block

    if middlewares:
        labels.append(f"traefik.http.routers.{router}.middlewares={','.join(middlewares)}")

    return labels


def _nginx_proxy_labels(proxy: dict[str, Any]) -> list[str]:
    """Generate nginx-proxy + acme-companion env-style labels."""
    domain = proxy.get("domain", "")
    port = proxy.get("port", 80)
    tls = proxy.get("tls", {})
    labels = [
        f"com.github.nginx-proxy.virtual-host={domain}",
        f"com.github.nginx-proxy.virtual-port={port}",
    ]
    if tls.get("enabled", True):
        email = tls.get("email", "")
        labels.append(f"com.github.nginx-proxy.letsencrypt-host={domain}")
        if email:
            labels.append(f"com.github.nginx-proxy.letsencrypt-email={email}")
    return labels


def _monitoring_labels(monitoring: dict[str, Any]) -> list[str]:
    scrape_path = monitoring.get("scrape_path", "/metrics")
    scrape_port = monitoring.get("scrape_port", "")
    interval = monitoring.get("scrape_interval", "15s")
    labels = [
        "prometheus.io/scrape=true",
        f"prometheus.io/path={scrape_path}",
        f"prometheus.io/interval={interval}",
    ]
    if scrape_port:
        labels.append(f"prometheus.io/port={scrape_port}")
    for key, val in monitoring.get("labels", {}).items():
        labels.append(f"prometheus.io/label.{key}={val}")
    return labels


def _logging_labels(logging_cfg: dict[str, Any]) -> list[str]:
    log_type = logging_cfg.get("type", "loki")
    labels_map = logging_cfg.get("labels", {})
    labels = [f"logging={log_type}"]
    for key, val in labels_map.items():
        labels.append(f"logging.label.{key}={val}")
    return labels


def generate_log_driver(service_name: str, accessories: dict[str, Any]) -> dict[str, Any] | None:
    """Generate Docker Compose logging driver config from accessories.logging."""
    logging_cfg = accessories.get("logging", {})
    if not logging_cfg.get("enabled", True) or not logging_cfg:
        return None

    log_type = logging_cfg.get("type", "loki")
    extra_labels = logging_cfg.get("labels", {})

    if log_type == "loki":
        tag_parts = {
            "job": service_name,
            **extra_labels,
        }
        return {
            "driver": "loki",
            "options": {
                "loki-url": "${LOKI_URL:-http://localhost:3100/loki/api/v1/push}",
                "loki-external-labels": ",".join(f"{k}={v}" for k, v in tag_parts.items()),
            },
        }
    elif log_type in ("cloudwatch", "awslogs"):
        return {
            "driver": "awslogs",
            "options": {
                "awslogs-group": f"/docker/{service_name}",
                "awslogs-region": "${AWS_DEFAULT_REGION:-us-east-1}",
                "tag": service_name,
            },
        }

    return None


def apply_accessories_to_compose(
    service_name: str,
    compose_data: dict[str, Any],
    accessories: dict[str, Any],
) -> dict[str, Any]:
    """
    High-level function: inject generated labels and log driver into a compose dict.
    Mutates and returns the compose_data.
    """
    import copy
    result = copy.deepcopy(compose_data)
    services = result.get("services", {})
    if not services:
        return result

    # Target the first service defined in the compose file
    first_svc_name = next(iter(services))
    first_svc = services[first_svc_name]

    generated_labels = generate_labels(service_name, accessories)
    new_labels = generated_labels.get("__first__", [])

    if new_labels:
        existing = first_svc.get("labels", [])
        if isinstance(existing, dict):
            existing = [f"{k}={v}" for k, v in existing.items()]
        first_svc["labels"] = existing + new_labels

    log_driver = generate_log_driver(service_name, accessories)
    if log_driver and "logging" not in first_svc:
        first_svc["logging"] = log_driver

    # Ensure the service is on the traefik-public network if proxy type is traefik
    proxy = accessories.get("proxy", {})
    if proxy.get("enabled", True) and proxy.get("type", "traefik") == "traefik":
        _ensure_traefik_network(result, first_svc_name)

    return result


def _ensure_traefik_network(compose_data: dict[str, Any], svc_name: str) -> None:
    networks = compose_data.setdefault("networks", {})
    if "traefik-public" not in networks:
        networks["traefik-public"] = {"external": True}

    svc = compose_data["services"][svc_name]
    svc_networks = svc.get("networks", [])
    if isinstance(svc_networks, dict):
        if "traefik-public" not in svc_networks:
            svc_networks["traefik-public"] = {}
    elif isinstance(svc_networks, list):
        if "traefik-public" not in svc_networks:
            svc_networks.append("traefik-public")
    else:
        svc["networks"] = ["traefik-public"]
