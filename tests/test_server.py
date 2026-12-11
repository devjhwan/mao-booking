import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_env(tmp_path, **extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOOKING_")}
    env["BOOKING_DB_PATH"] = str(tmp_path / "nested" / "dir" / "booking.db")
    env.update(extra)
    return env


def test_exits_nonzero_without_token(tmp_path):
    for env in (run_env(tmp_path), run_env(tmp_path, BOOKING_ADMIN_TOKEN="")):
        result = subprocess.run([sys.executable, "-m", "booking"], cwd=ROOT, env=env, timeout=30, capture_output=True)
        assert result.returncode != 0


def test_serves_on_port(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = run_env(tmp_path, BOOKING_ADMIN_TOKEN="t", BOOKING_PORT=str(port))
    proc = subprocess.Popen([sys.executable, "-m", "booking"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 20
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/settings") as resp:
                    assert resp.status == 200
                    break
            except OSError:
                if time.time() > deadline:
                    raise
                time.sleep(0.2)
        assert (tmp_path / "nested" / "dir" / "booking.db").exists()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
