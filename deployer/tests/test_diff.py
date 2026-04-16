from pathlib import Path
import yaml
import pytest
from deployer.diff import list_all_services, services_to_matrix


@pytest.fixture
def repo_with_services(tmp_path):
    services = tmp_path / "services"
    for name in ["myapp", "api", "worker"]:
        svc_dir = services / name
        svc_dir.mkdir(parents=True)
        (svc_dir / "docker-compose.yml").write_text("services:\n  app:\n    image: nginx\n")
        (svc_dir / "deploy.yml").write_text(yaml.dump({
            "service": name,
            "environment": "prod",
            "target": {
                "host": "example.com",
                "user": "deploy",
                "credential": "prod-key",
                "working_dir": f"/opt/stacks/{name}",
            },
        }))
    return tmp_path


def test_list_all_services(repo_with_services):
    services = list_all_services(repo_with_services)
    names = [s.name for s in services]
    assert sorted(names) == ["api", "myapp", "worker"]


def test_list_all_services_empty(tmp_path):
    assert list_all_services(tmp_path) == []


def test_services_to_matrix(repo_with_services):
    services = list_all_services(repo_with_services)
    matrix = services_to_matrix(services)
    assert len(matrix) == 3
    assert all("name" in m and "environment" in m and "path" in m for m in matrix)


def test_incomplete_service_not_listed(tmp_path):
    svc = tmp_path / "services" / "incomplete"
    svc.mkdir(parents=True)
    (svc / "deploy.yml").write_text("service: incomplete")
    # Missing docker-compose.yml → should not appear
    services = list_all_services(tmp_path)
    assert not any(s.name == "incomplete" for s in services)
