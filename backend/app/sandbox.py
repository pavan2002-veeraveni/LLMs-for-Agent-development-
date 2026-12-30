"""Isolated Docker-only sandbox execution for untrusted candidate code."""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .config import SANDBOX_IMAGE, SANDBOX_TIMEOUT
from .ingestion import discover_entry

MAX_OUTPUT_BYTES = 64 * 1024


class SandboxUnavailable(RuntimeError):
    """Raised when Docker CLI or daemon is unavailable (fail-closed)."""


def _force_remove_container(name: str) -> None:
    """Best-effort cleanup so timed-out or runaway containers never linger."""
    try:
        subprocess.run(
            ["docker", "rm", "-f", name],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception:
        pass


def run_candidate(
    submission: Path,
    command: list[str] | None = None,
    timeout: int = SANDBOX_TIMEOUT,
) -> dict[str, Any]:
    """Execute a candidate repository inside a hardened, no-network Docker container."""
    if timeout <= 0:
        raise ValueError("Sandbox timeout must be greater than zero")
    if not shutil.which("docker"):
        raise SandboxUnavailable(
            "Docker is required for isolated candidate execution and was not found"
        )
    probe = subprocess.run(["docker", "info"], capture_output=True, text=True, timeout=10)
    if probe.returncode:
        raise SandboxUnavailable(
            "Docker daemon is unavailable; candidate code was not executed"
        )
    command = command or discover_entry(submission)
    runtime = command[0]
    image = SANDBOX_IMAGE if runtime == "python" else "node:20-slim"
    inner = (["python", "-I"] if runtime == "python" else ["node"]) + command[1:]
    container_name = f"assessment-sandbox-{uuid.uuid4().hex[:12]}"
    args = [
        "docker", "run",
        "--rm",
        "--name", container_name,
        "--network=none",
        "--read-only",
        "--tmpfs", "/tmp:rw,noexec,nosuid,size=32m",
        "--memory=256m",
        "--cpus=1",
        "--pids-limit=64",
        "--user=65534:65534",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--mount", f"type=bind,src={submission.resolve()},dst=/submission,readonly",
        "--workdir", "/submission",
        image,
        *inner,
    ]
    start = time.monotonic()
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    exceeded = threading.Event()

    def drain(stream: Any, key: str) -> None:
        while True:
            chunk = stream.read(4096)
            if not chunk:
                break
            remaining = MAX_OUTPUT_BYTES - len(buffers[key])
            if remaining > 0:
                buffers[key].extend(chunk[:remaining])
            if len(chunk) > remaining:
                exceeded.set()
                p.kill()
                break

    threads = [
        threading.Thread(target=drain, args=(p.stdout, "stdout"), daemon=True),
        threading.Thread(target=drain, args=(p.stderr, "stderr"), daemon=True),
    ]
    for thread in threads:
        thread.start()
    try:
        p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
        _force_remove_container(container_name)
        for thread in threads:
            thread.join(timeout=1)
        return {
            "status": "timeout",
            "command": command,
            "container_name": container_name,
            "exit_code": None,
            "stdout": buffers["stdout"].decode(errors="replace")[-4000:],
            "stderr": buffers["stderr"].decode(errors="replace")[-2000:],
            "duration_seconds": round(time.monotonic() - start, 3),
            "timeout_seconds": timeout,
        }
    for thread in threads:
        thread.join(timeout=1)
    if exceeded.is_set():
        _force_remove_container(container_name)
    elapsed = round(time.monotonic() - start, 3)
    return {
        "status": "output_limit" if exceeded.is_set() else "completed",
        "command": command,
        "container_name": container_name,
        "exit_code": p.returncode,
        "stdout": buffers["stdout"].decode(errors="replace")[-4000:],
        "stderr": buffers["stderr"].decode(errors="replace")[-2000:],
        "duration_seconds": elapsed,
        "timeout_seconds": timeout,
        "output_limit_bytes": MAX_OUTPUT_BYTES,
    }
