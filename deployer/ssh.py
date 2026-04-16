from __future__ import annotations

import io
import logging
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Generator

import paramiko

from .credentials import resolve_known_hosts, temp_ssh_key

logger = logging.getLogger(__name__)


class SSHError(Exception):
    pass


class RemoteCommandError(SSHError):
    def __init__(self, command: str, exit_code: int, stdout: str, stderr: str):
        self.command = command
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr
        super().__init__(f"Command failed (exit {exit_code}): {command}\n{stderr}")


@contextmanager
def ssh_connection(
    host: str,
    user: str,
    credential: str,
    port: int = 22,
    known_hosts_secret: str | None = None,
) -> Generator["SSHClient", None, None]:
    client = SSHClient(host=host, user=user, credential=credential, port=port, known_hosts_secret=known_hosts_secret)
    try:
        client.connect()
        yield client
    finally:
        client.close()


class SSHClient:
    def __init__(
        self,
        host: str,
        user: str,
        credential: str,
        port: int = 22,
        known_hosts_secret: str | None = None,
    ):
        self.host = host
        self.user = user
        self.credential = credential
        self.port = port
        self.known_hosts_secret = known_hosts_secret
        self._client: paramiko.SSHClient | None = None
        self._key_path: str | None = None
        self._known_hosts_path: str | None = None

    def connect(self) -> None:
        self._client = paramiko.SSHClient()

        known_hosts_content = None
        if self.known_hosts_secret:
            known_hosts_content = resolve_known_hosts(self.known_hosts_secret)

        if known_hosts_content:
            fd, self._known_hosts_path = tempfile.mkstemp(prefix="dockerdeployer-kh-")
            os.chmod(self._known_hosts_path, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(known_hosts_content)
            self._client.load_host_keys(self._known_hosts_path)
            self._client.set_missing_host_key_policy(paramiko.RejectPolicy())
        else:
            # Warn but proceed — enforce known_hosts in production via known_hosts_secret
            logger.warning("No known_hosts configured for %s; using AutoAddPolicy (not recommended for production)", self.host)
            self._client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        fd, self._key_path = tempfile.mkstemp(prefix="dockerdeployer-key-", suffix=".pem")
        os.chmod(self._key_path, 0o600)

        from .credentials import resolve_ssh_key
        key_content = resolve_ssh_key(self.credential)
        with os.fdopen(fd, "w") as f:
            f.write(key_content)
            if not key_content.endswith("\n"):
                f.write("\n")

        try:
            self._client.connect(
                hostname=self.host,
                port=self.port,
                username=self.user,
                key_filename=self._key_path,
                timeout=30,
                look_for_keys=False,
                allow_agent=False,
            )
            logger.info("Connected to %s@%s:%d", self.user, self.host, self.port)
        except paramiko.AuthenticationException as e:
            raise SSHError(f"Authentication failed for {self.user}@{self.host}: {e}") from e
        except paramiko.SSHException as e:
            raise SSHError(f"SSH error connecting to {self.host}: {e}") from e
        except OSError as e:
            raise SSHError(f"Network error connecting to {self.host}:{self.port}: {e}") from e

    def close(self) -> None:
        if self._client:
            self._client.close()
            self._client = None
        for path in [self._key_path, self._known_hosts_path]:
            if path:
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    pass
        self._key_path = None
        self._known_hosts_path = None

    def run(self, command: str, timeout: int = 60) -> tuple[str, str]:
        """Run a command, return (stdout, stderr). Raises RemoteCommandError on non-zero exit."""
        if not self._client:
            raise SSHError("Not connected")
        logger.debug("Remote: %s", command)
        stdin, stdout_channel, stderr_channel = self._client.exec_command(command, timeout=timeout)
        stdout = stdout_channel.read().decode(errors="replace").strip()
        stderr = stderr_channel.read().decode(errors="replace").strip()
        exit_code = stdout_channel.channel.recv_exit_status()
        if exit_code != 0:
            raise RemoteCommandError(command, exit_code, stdout, stderr)
        return stdout, stderr

    def run_silent(self, command: str, timeout: int = 60) -> tuple[int, str, str]:
        """Run a command, return (exit_code, stdout, stderr) without raising."""
        if not self._client:
            raise SSHError("Not connected")
        _, stdout_channel, stderr_channel = self._client.exec_command(command, timeout=timeout)
        stdout = stdout_channel.read().decode(errors="replace").strip()
        stderr = stderr_channel.read().decode(errors="replace").strip()
        exit_code = stdout_channel.channel.recv_exit_status()
        return exit_code, stdout, stderr

    def upload_file(self, local_content: str | bytes, remote_path: str) -> None:
        """Upload content to a remote path via SFTP."""
        if not self._client:
            raise SSHError("Not connected")
        sftp = self._client.open_sftp()
        try:
            self._sftp_mkdir_p(sftp, str(Path(remote_path).parent))
            if isinstance(local_content, str):
                local_content = local_content.encode()
            with sftp.open(remote_path, "w") as f:
                f.write(local_content)
            logger.debug("Uploaded %d bytes to %s", len(local_content), remote_path)
        finally:
            sftp.close()

    def download_file(self, remote_path: str) -> str:
        """Download a remote file and return its content as a string."""
        if not self._client:
            raise SSHError("Not connected")
        sftp = self._client.open_sftp()
        try:
            with sftp.open(remote_path, "r") as f:
                return f.read().decode(errors="replace")
        except FileNotFoundError:
            raise SSHError(f"Remote file not found: {remote_path}")
        finally:
            sftp.close()

    def file_exists(self, remote_path: str) -> bool:
        if not self._client:
            raise SSHError("Not connected")
        sftp = self._client.open_sftp()
        try:
            sftp.stat(remote_path)
            return True
        except FileNotFoundError:
            return False
        finally:
            sftp.close()

    def _sftp_mkdir_p(self, sftp: paramiko.SFTPClient, remote_dir: str) -> None:
        parts = Path(remote_dir).parts
        current = ""
        for part in parts:
            current = str(Path(current) / part) if current else part
            if current in ("", "/"):
                continue
            try:
                sftp.stat(current)
            except FileNotFoundError:
                sftp.mkdir(current)


def preflight_check(client: SSHClient, working_dir: str, required_networks: list[str] | None = None) -> list[str]:
    """Run pre-deployment sanity checks. Returns list of warnings (empty = all good)."""
    warnings: list[str] = []

    # Docker daemon
    code, _, err = client.run_silent("docker info > /dev/null 2>&1")
    if code != 0:
        raise SSHError(f"Docker daemon not running on {client.host}: {err}")

    # Docker Compose plugin
    code, _, _ = client.run_silent("docker compose version > /dev/null 2>&1")
    if code != 0:
        raise SSHError(f"Docker Compose plugin not found on {client.host}")

    # Disk space (warn if <1GB free)
    code, stdout, _ = client.run_silent(f"df -BG --output=avail {working_dir} 2>/dev/null | tail -1")
    if code == 0:
        try:
            avail_gb = int(stdout.strip().rstrip("G"))
            if avail_gb < 1:
                warnings.append(f"Low disk space on {client.host}: {avail_gb}GB available in {working_dir}")
        except (ValueError, AttributeError):
            pass

    # Required Docker networks
    for network in (required_networks or []):
        code, _, _ = client.run_silent(f"docker network ls --filter name={network} --format '{{{{.Name}}}}' | grep -q '^{network}$'")
        if code != 0:
            warnings.append(f"Docker network '{network}' not found on {client.host}")

    return warnings
