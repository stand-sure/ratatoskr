"""A real ``api-agent`` process exits cleanly when asked to stop.

The unit tests in test_resource_management.py check the lifespan wiring; this one
starts the actual server, because the bug it guards against (the server cleaning up
on SIGTERM/SIGINT but never exiting) only shows in a running uvicorn.
"""

import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_healthy(port: int, proc: subprocess.Popen, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError(f"server exited early with {proc.returncode}")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as r:
                if r.status == 200:
                    return
        except OSError:
            pass
        time.sleep(0.2)
    raise AssertionError("server never became healthy")


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT], ids=["SIGTERM", "SIGINT"])
def test_server_exits_on_signal(sig, tmp_path):
    port = _free_port()
    env = {
        **os.environ,
        "API_AGENT_HOST": "127.0.0.1",
        "API_AGENT_PORT": str(port),
        "API_AGENT_RECIPE_PERSISTENCE": "memory",
        "API_AGENT_LOG_FORMAT": "console",
        "XDG_CACHE_HOME": str(tmp_path),
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "api_agent"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        _wait_healthy(port, proc)
        proc.send_signal(sig)
        try:
            out, _ = proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, _ = proc.communicate()
            pytest.fail(f"server still running 15 s after {sig.name}:\n{out[-2000:]}")
        # uvicorn re-raises the signal after a clean shutdown, so a SIGTERM exit
        # reports -15: the conventional "stopped by SIGTERM" status, not a crash.
        assert proc.returncode in (0, -sig), out[-2000:]
        assert "shutdown_cleanup_complete" in out, out[-2000:]
        assert "Application shutdown complete" in out, out[-2000:]
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
