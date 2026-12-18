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

import httpx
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


def _start(tmp_path) -> tuple[subprocess.Popen, int]:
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
    return proc, port


def _stop_and_check(proc: subprocess.Popen, sig: signal.Signals) -> str:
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
    return out


def test_server_exits_with_open_mcp_stream(tmp_path):
    """A client holding the MCP event stream open does not keep the server running."""
    proc, port = _start(tmp_path)
    try:
        _wait_healthy(port, proc)
        url = f"http://127.0.0.1:{port}/mcp"
        accept = {"Accept": "application/json, text/event-stream"}
        with httpx.Client(timeout=httpx.Timeout(5.0, read=None)) as client:
            init = client.post(
                url,
                headers=accept,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "shutdown-test", "version": "1"},
                    },
                },
            )
            session = {"mcp-session-id": init.headers["mcp-session-id"]}
            client.post(
                url,
                headers={**accept, **session},
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
            stream_headers = {"Accept": "text/event-stream", **session}
            with client.stream("GET", url, headers=stream_headers) as stream:
                assert stream.status_code == 200
                _stop_and_check(proc, signal.SIGTERM)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT], ids=["SIGTERM", "SIGINT"])
def test_server_exits_on_signal(sig, tmp_path):
    proc, port = _start(tmp_path)
    try:
        _wait_healthy(port, proc)
        _stop_and_check(proc, sig)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_main_bounds_graceful_shutdown(monkeypatch):
    """main() caps uvicorn's wait for open requests, so cleanup runs before a kill."""
    from unittest.mock import patch

    import api_agent.__main__ as entry

    monkeypatch.setattr(sys, "argv", ["api-agent"])
    with (
        patch.object(entry.uvicorn, "run") as run,
        patch.object(entry, "create_app", return_value=object()),
    ):
        entry.main()
    assert run.call_args.kwargs["timeout_graceful_shutdown"] == entry.GRACEFUL_SHUTDOWN_SECONDS
    assert entry.GRACEFUL_SHUTDOWN_SECONDS <= 5  # leaves cleanup time before multi's 10 s kill
