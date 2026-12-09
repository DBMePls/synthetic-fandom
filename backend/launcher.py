from __future__ import annotations

import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from backend.core.security import (
    AccessSecurityConfig,
    is_loopback_host,
    validate_bind_security,
)
from backend.main import create_app


def resolve_data_dir() -> Path:
    """Resolve writable ./data directory next to the executable when frozen, or repo/env in dev."""
    if getattr(sys, "frozen", False):
        data_dir = Path(sys.executable).resolve().parent / "data"
    else:
        data_dir = Path(os.environ.get("FANDOM_SIM_DB_DIR", "./data")).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    os.environ["FANDOM_SIM_DB_DIR"] = str(data_dir)
    return data_dir


def find_open_port(
    host: str = "127.0.0.1", start_port: int = 8000, max_tries: int = 50
) -> int:
    """Find the first available TCP port on the target host starting from start_port."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    for port in range(start_port, start_port + max(1, max_tries)):
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, port))
                return port
            except OSError:
                continue
    raise RuntimeError(
        f"No open port found on {host} in range {start_port}-{start_port + max_tries - 1}"
    )


def _open_browser_when_ready(url: str, *, timeout_seconds: float = 15.0) -> None:
    health_url = f"{url}/health"
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as resp:
                if resp.status == 200:
                    webbrowser.open(url)
                    return
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.25)


def main() -> None:
    load_dotenv()
    sec_cfg = AccessSecurityConfig.from_env()
    validate_bind_security(sec_cfg)

    data_dir = resolve_data_dir()
    port = find_open_port(host=sec_cfg.host, start_port=sec_cfg.port)
    browser_host = (
        "127.0.0.1"
        if sec_cfg.host in ("0.0.0.0", "::", "localhost", "127.0.0.1")
        else sec_cfg.host
    )
    url = f"http://{browser_host}:{port}"

    print("=" * 60)
    print(f"  synthetic-fandom is running at {url} (bind: {sec_cfg.host}:{port})")
    print(f"  Data folder: {data_dir}")
    if sec_cfg.allowed_networks:
        print(f"  Allowed IPs/CIDRs: {', '.join(str(n) for n in sec_cfg.allowed_networks)}")
    if sec_cfg.access_password:
        print("  Access password protection: ENABLED")
    print("  Keep this window open while using synthetic-fandom.")
    print("  Press Ctrl+C to stop.")
    print("=" * 60, flush=True)

    if is_loopback_host(sec_cfg.host) or sec_cfg.host in ("0.0.0.0", "::"):
        threading.Thread(
            target=_open_browser_when_ready,
            args=(url,),
            daemon=True,
        ).start()

    fastapi_app = create_app(
        db_path=data_dir / "fandom_sim.db",
        security_config=sec_cfg,
    )
    uvicorn.run(fastapi_app, host=sec_cfg.host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
