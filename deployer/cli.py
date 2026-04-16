from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

import typer
import yaml
from rich.console import Console
from rich.table import Table

from .accessory import apply_accessories_to_compose
from .config import ConfigError, load_environment_vars, load_service_config
from .credentials import credential_exists
from .diff import get_changed_services, list_all_services, services_to_matrix
from .rollback import get_rollback_versions, load_previous_state, rollback_to_state, save_state
from .ssh import SSHError, preflight_check, ssh_connection

app = typer.Typer(name="dockerdeployer", help="GitOps Docker Compose deployment system", add_completion=False)
console = Console()
err_console = Console(stderr=True)


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _repo_root() -> Path:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, check=True,
        )
        return Path(result.stdout.strip())
    except subprocess.CalledProcessError:
        return Path.cwd()


def _git_sha() -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        )
        return result.stdout.strip()
    except subprocess.CalledProcessError:
        return "unknown"


@app.command()
def deploy(
    service_path: str = typer.Argument(..., help="Path to service directory (e.g. services/myapp)"),
    environment: Optional[str] = typer.Option(None, "--environment", "-e", help="Override environment from deploy.yml"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Validate and show what would happen without deploying"),
    force: bool = typer.Option(False, "--force", help="Deploy even if no changes detected"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Deploy a service stack to its target server."""
    _setup_logging(verbose)
    repo_root = _repo_root()
    svc_dir = Path(service_path) if Path(service_path).is_absolute() else repo_root / service_path

    try:
        config = load_service_config(svc_dir)
    except ConfigError as e:
        err_console.print(f"[red]Config error:[/red] {e}")
        raise typer.Exit(1)

    env_name = environment or config.environment
    env_vars = load_environment_vars(env_name, repo_root / "environments")

    with open(config.compose_file) as f:
        compose_data = yaml.safe_load(f)

    merged_compose = apply_accessories_to_compose(config.service, compose_data, config.accessories)
    merged_compose_str = yaml.dump(merged_compose, default_flow_style=False)

    if dry_run:
        console.print(f"[bold cyan]Dry run for {config.service}[/bold cyan]")
        console.print(f"  Target: {config.target['user']}@{config.target['host']}:{config.target.get('port', 22)}")
        console.print(f"  Working dir: {config.target['working_dir']}")
        console.print(f"  Environment: {env_name}")
        console.print(f"  Credential: {config.target['credential']} (exists: {credential_exists(config.target['credential'])})")
        console.print("\n[bold]Merged docker-compose.yml:[/bold]")
        console.print(merged_compose_str)
        return

    target = config.target
    console.print(f"[bold green]Deploying {config.service}[/bold green] → {target['host']}")

    try:
        with ssh_connection(
            host=target["host"],
            user=target["user"],
            credential=target["credential"],
            port=target.get("port", 22),
        ) as client:
            from .compose import ComposeDeployer

            # Pre-flight
            console.print("  Running pre-flight checks...")
            warnings = preflight_check(client, target["working_dir"])
            for w in warnings:
                console.print(f"  [yellow]⚠[/yellow] {w}")

            deployer = ComposeDeployer(client, config)

            # Save current state for rollback
            current_state = deployer.save_state()
            git_sha = _git_sha()
            keep = config.deploy.get("rollback", {}).get("keep_versions", 3)
            save_state(client, target["working_dir"], config.service, git_sha, current_state.get("images", {}), keep)

            # Pre-hooks
            for hook in config.deploy.get("pre_hooks", []):
                console.print(f"  Running pre-hook: {hook.get('name', hook['command'][:40])}")
                deployer.run_hook(hook)

            # Upload and deploy
            console.print("  Uploading stack files...")
            deployer.upload_stack(merged_compose_str, env_vars)

            console.print("  Pulling images...")
            deployer.pull()

            console.print("  Starting containers...")
            deployer.up()

            # Wait for healthy
            timeout = config.deploy.get("timeout", 300)
            console.print("  Waiting for containers to be healthy...")
            healthy = deployer.wait_healthy(timeout=min(timeout, 120))
            if not healthy:
                console.print("  [yellow]⚠ Containers may not be fully healthy yet[/yellow]")

            # Post-hooks
            for hook in config.deploy.get("post_hooks", []):
                console.print(f"  Running post-hook: {hook.get('name', hook['command'][:40])}")
                deployer.run_hook(hook)

        console.print(f"[bold green]✓ {config.service} deployed successfully[/bold green]")

    except SSHError as e:
        err_console.print(f"[red]SSH error:[/red] {e}")
        raise typer.Exit(1)
    except Exception as e:
        err_console.print(f"[red]Deploy failed:[/red] {e}")
        raise typer.Exit(1)


@app.command()
def validate(
    service_path: Optional[str] = typer.Argument(None, help="Service directory (omit to validate all or --changed-only)"),
    all_services: bool = typer.Option(False, "--all", help="Validate all services"),
    changed_only: bool = typer.Option(False, "--changed-only", help="Validate only git-changed services"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Validate service configuration files."""
    _setup_logging(verbose)
    repo_root = _repo_root()
    errors: list[str] = []

    if service_path:
        svc_dirs = [Path(service_path) if Path(service_path).is_absolute() else repo_root / service_path]
    elif changed_only:
        svc_dirs = get_changed_services(repo_root)
    else:
        svc_dirs = list_all_services(repo_root)

    for svc_dir in svc_dirs:
        try:
            load_service_config(svc_dir)
            console.print(f"  [green]✓[/green] {svc_dir.name}")
        except ConfigError as e:
            console.print(f"  [red]✗[/red] {svc_dir.name}: {e}")
            errors.append(str(e))

    if errors:
        raise typer.Exit(1)


@app.command()
def rollback(
    service_name: str = typer.Argument(..., help="Service name to rollback"),
    to_version: Optional[str] = typer.Option(None, "--to-version", help="Specific image digest to rollback to"),
    list_versions: bool = typer.Option(False, "--list", help="List available rollback versions"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Rollback a service to a previous deployment."""
    _setup_logging(verbose)
    repo_root = _repo_root()

    # Find the service directory
    svc_dir = None
    for d in list_all_services(repo_root):
        if d.name == service_name:
            svc_dir = d
            break
    if not svc_dir:
        err_console.print(f"[red]Service '{service_name}' not found[/red]")
        raise typer.Exit(1)

    try:
        config = load_service_config(svc_dir)
    except ConfigError as e:
        err_console.print(f"[red]Config error:[/red] {e}")
        raise typer.Exit(1)

    target = config.target
    with ssh_connection(host=target["host"], user=target["user"], credential=target["credential"], port=target.get("port", 22)) as client:
        if list_versions:
            versions = get_rollback_versions(client, target["working_dir"])
            if not versions:
                console.print("No rollback history found.")
                return
            table = Table("Index", "Deployed At", "Git SHA", "Images")
            for i, v in enumerate(versions):
                images = ", ".join(f"{k}: {v2[:16]}..." for k, v2 in v.get("images", {}).items())
                table.add_row(str(i), v.get("deployed_at", "?"), v.get("git_sha", "?")[:12], images)
            console.print(table)
            return

        state = load_previous_state(client, target["working_dir"])
        if not state:
            err_console.print("[red]No rollback state available[/red]")
            raise typer.Exit(1)

        console.print(f"Rolling back {service_name} to git_sha={state.get('git_sha', '?')[:12]}")
        rollback_to_state(client, target["working_dir"], state)
        console.print(f"[bold green]✓ Rollback complete[/bold green]")


@app.command()
def status(
    service_name: str = typer.Argument(..., help="Service name"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Show running container status for a service."""
    _setup_logging(verbose)
    repo_root = _repo_root()

    svc_dir = None
    for d in list_all_services(repo_root):
        if d.name == service_name:
            svc_dir = d
            break
    if not svc_dir:
        err_console.print(f"[red]Service '{service_name}' not found[/red]")
        raise typer.Exit(1)

    config = load_service_config(svc_dir)
    target = config.target
    with ssh_connection(host=target["host"], user=target["user"], credential=target["credential"], port=target.get("port", 22)) as client:
        from .compose import ComposeDeployer
        deployer = ComposeDeployer(client, config)
        console.print(deployer.ps())


@app.command()
def logs(
    service_name: str = typer.Argument(..., help="Service name"),
    tail: int = typer.Option(100, "--tail", "-n"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Fetch recent logs for a service."""
    _setup_logging(verbose)
    repo_root = _repo_root()

    svc_dir = None
    for d in list_all_services(repo_root):
        if d.name == service_name:
            svc_dir = d
            break
    if not svc_dir:
        err_console.print(f"[red]Service '{service_name}' not found[/red]")
        raise typer.Exit(1)

    config = load_service_config(svc_dir)
    target = config.target
    with ssh_connection(host=target["host"], user=target["user"], credential=target["credential"], port=target.get("port", 22)) as client:
        from .compose import ComposeDeployer
        deployer = ComposeDeployer(client, config)
        console.print(deployer.logs(tail=tail))


@app.command(name="list")
def list_cmd(verbose: bool = typer.Option(False, "--verbose", "-v")) -> None:
    """List all services and their configuration."""
    _setup_logging(verbose)
    repo_root = _repo_root()
    services = list_all_services(repo_root)

    if not services:
        console.print("No services found under services/")
        return

    table = Table("Service", "Environment", "Host", "Credential")
    for svc_dir in services:
        try:
            cfg = load_service_config(svc_dir)
            table.add_row(
                cfg.service,
                cfg.environment,
                cfg.target["host"],
                cfg.target["credential"],
            )
        except ConfigError as e:
            table.add_row(svc_dir.name, "[red]ERROR[/red]", str(e), "")
    console.print(table)


@app.command()
def diff(
    from_ref: str = typer.Option("HEAD~1", "--from"),
    to_ref: str = typer.Option("HEAD", "--to"),
    output_json: bool = typer.Option(False, "--output-json", help="Output GitHub Actions matrix JSON"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Show which services would be deployed based on git changes."""
    _setup_logging(verbose)
    repo_root = _repo_root()
    services = get_changed_services(repo_root, from_ref=from_ref, to_ref=to_ref)

    if output_json:
        matrix = services_to_matrix(services)
        print(json.dumps(matrix))
        return

    if not services:
        console.print("No changed services detected.")
        return

    console.print("[bold]Changed services:[/bold]")
    for svc in services:
        console.print(f"  • {svc.name}")


@app.command()
def credentials_check(
    name: str = typer.Argument(..., help="Credential name to check"),
) -> None:
    """Verify a credential can be resolved without printing its value."""
    if credential_exists(name):
        console.print(f"[green]✓[/green] Credential '{name}' is available")
    else:
        err_console.print(f"[red]✗[/red] Credential '{name}' not found")
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
