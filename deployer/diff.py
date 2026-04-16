from __future__ import annotations

import json
import subprocess
from pathlib import Path


def get_changed_services(
    repo_root: Path,
    from_ref: str = "HEAD~1",
    to_ref: str = "HEAD",
    services_dir: str = "services",
) -> list[Path]:
    """Return a list of service directories that have changed between two git refs."""
    try:
        result = subprocess.run(
            ["git", "diff", "--name-only", from_ref, to_ref],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        )
        changed_files = result.stdout.splitlines()
    except subprocess.CalledProcessError:
        # Fallback: treat all services as changed (e.g. first commit)
        return list_all_services(repo_root, services_dir)

    changed_dirs: set[Path] = set()
    for path_str in changed_files:
        path = Path(path_str)
        parts = path.parts
        if len(parts) >= 2 and parts[0] == services_dir:
            service_dir = repo_root / parts[0] / parts[1]
            if (service_dir / "deploy.yml").exists() and (service_dir / "docker-compose.yml").exists():
                changed_dirs.add(service_dir)

    return sorted(changed_dirs)


def list_all_services(repo_root: Path, services_dir: str = "services") -> list[Path]:
    """Return all valid service directories under services/."""
    base = repo_root / services_dir
    if not base.exists():
        return []
    return sorted(
        d for d in base.iterdir()
        if d.is_dir() and (d / "deploy.yml").exists() and (d / "docker-compose.yml").exists()
    )


def services_to_matrix(service_dirs: list[Path]) -> list[dict[str, str]]:
    """Convert service dirs to a GitHub Actions matrix-compatible list."""
    import yaml

    matrix: list[dict[str, str]] = []
    for svc_dir in service_dirs:
        deploy_file = svc_dir / "deploy.yml"
        try:
            with open(deploy_file) as f:
                data = yaml.safe_load(f) or {}
            matrix.append({
                "name": svc_dir.name,
                "path": str(svc_dir),
                "environment": data.get("environment", "prod"),
            })
        except Exception:
            continue
    return matrix


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--output-json", action="store_true")
    parser.add_argument("--from-ref", default="HEAD~1")
    parser.add_argument("--to-ref", default="HEAD")
    args = parser.parse_args()

    repo_root = Path(__file__).parent.parent
    services = get_changed_services(repo_root, from_ref=args.from_ref, to_ref=args.to_ref)
    matrix = services_to_matrix(services)
    print(json.dumps(matrix))
