#!/usr/bin/env python3
"""End-to-end smoke test against a real uvicorn process.

Starts the API on a free port with a throwaway state directory, then checks:

    1. GET  /health                     the app and its tool registry loaded
    2. POST /tickets (no token)         the write route refuses it (401)
    3. POST /tickets                    a refund ticket is staged, not executed
    4. GET  /tickets/{thread}           the staged action is readable
    5. POST /tickets/{thread}/approval  approving executes exactly once
    6. POST /tickets/{thread}/approval  a second approval is refused (409)

    python scripts/smoke.py               # quiet unless something fails
    python scripts/smoke.py --verbose     # stream the server log

Exits 0 only if every check passes. The server is always stopped and the
temporary state directory always removed.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
HEALTH_TIMEOUT_S = 40.0


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def request_json(
    url: str,
    payload: dict[str, Any] | None = None,
    timeout: float = 15.0,
    token: str | None = None,
    operator_token: str | None = None,
) -> tuple[int, dict[str, Any]]:
    """Return (status, body). An HTTP error status is returned, not raised."""
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"content-type": "application/json"} if data else {}
    if token:
        headers["X-Demo-Token"] = token
        headers["X-Operator-Token"] = operator_token or "demo-approver"
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return int(response.status), json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:  # 4xx and 5xx are expected in one check
        body = exc.read().decode("utf-8") or "{}"
        try:
            return int(exc.code), json.loads(body)
        except json.JSONDecodeError:
            return int(exc.code), {"detail": body}


def wait_for_health(base: str, process: subprocess.Popen[bytes]) -> dict[str, Any]:
    deadline = time.time() + HEALTH_TIMEOUT_S
    last_error = "no attempt made"
    while time.time() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"server exited early with code {process.returncode}")
        try:
            status, body = request_json(f"{base}/health", timeout=3.0)
            if status == 200:
                return body
            last_error = f"health returned {status}"
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last_error = str(exc)
        time.sleep(0.25)
    raise RuntimeError(f"server did not become healthy in {HEALTH_TIMEOUT_S:g}s ({last_error})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="smoke test the running API")
    parser.add_argument("--verbose", action="store_true", help="stream the server log to stderr")
    args = parser.parse_args(argv)

    port = free_port()
    base = f"http://127.0.0.1:{port}"
    thread_id = "smoke-1"
    state_dir = tempfile.mkdtemp(prefix="support-smoke-")
    log_path = Path(state_dir) / "server.log"

    env = {
        **os.environ,
        "SUPPORT_AGENT_STATE_DIR": state_dir,
        "SUPPORT_AGENT_CHECKPOINTER": "sqlite",
        "SUPPORT_AGENT_PROVIDER": "stub",
        "SUPPORT_AGENT_LOG_LEVEL": "INFO",
        "PYTHONUNBUFFERED": "1",
    }
    checks: list[tuple[str, bool, str]] = []

    with log_path.open("wb") as log_file:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "support_agent.api:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            cwd=str(ROOT),
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        try:
            health = wait_for_health(base, process)
            checks.append(
                (
                    "health",
                    health.get("status") == "ok" and len(health.get("tools", [])) == 6,
                    f"status={health.get('status')} tools={len(health.get('tools', []))} "
                    f"provider={health.get('provider')}",
                )
            )

            # The write routes are token gated, so read the token the way the
            # console does instead of assuming they are open.
            _, config = request_json(f"{base}/config")
            token = config.get("demo_token") or ""
            operator = config.get("operator_token") or "demo-approver"
            status, refused = request_json(
                f"{base}/tickets",
                {"message": "Where is my order ORD-1001?", "thread_id": "smoke-refused"},
            )
            checks.append(
                (
                    "write route refuses an unauthenticated call",
                    status == 401,
                    f"POST /tickets without the token returned {status}",
                )
            )

            status, ticket = request_json(
                f"{base}/tickets",
                {
                    "message": "I want a refund for ORD-1007, the lamp arrived damaged.",
                    "thread_id": thread_id,
                },
                token=token,
            )
            pending = ticket.get("pending_action") or {}
            checks.append(
                (
                    "ticket staged",
                    status == 200
                    and ticket.get("status") == "awaiting_approval"
                    and pending.get("order_id") == "ORD-1007"
                    and "issue_refund" not in ticket.get("tools_called", []),
                    f"status={ticket.get('status')} tools={ticket.get('tools_called')}",
                )
            )

            status, state = request_json(f"{base}/tickets/{thread_id}")
            checks.append(
                (
                    "state readable",
                    status == 200 and (state.get("pending_action") or {}).get("amount") == 89.0,
                    f"status={state.get('status')} "
                    f"pending={(state.get('pending_action') or {}).get('type')}",
                )
            )

            status, approved = request_json(
                f"{base}/tickets/{thread_id}/approval",
                {"decision": "approved", "approver": "smoke-test"},
                token=token,
                operator_token=operator,
            )
            checks.append(
                (
                    "approval executes",
                    status == 200
                    and approved.get("status") == "resolved"
                    and (approved.get("action_result") or {}).get("status") == "issued",
                    f"status={approved.get('status')} tools={approved.get('tools_called')}",
                )
            )

            status, _ = request_json(
                f"{base}/tickets/{thread_id}/approval",
                {"decision": "approved", "approver": "smoke-test"},
                token=token,
                operator_token=operator,
            )
            checks.append(("gate closes", status == 409, f"second approval returned {status}"))
        finally:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    if args.verbose:
        sys.stderr.write(log_path.read_text(encoding="utf-8", errors="replace"))
    server_log = log_path.read_text(encoding="utf-8", errors="replace").strip()
    for leftover in sorted(Path(state_dir).glob("*"), reverse=True):
        leftover.unlink(missing_ok=True)
    Path(state_dir).rmdir()

    failed = [name for name, ok, _ in checks if not ok]
    for name, ok, detail in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    print(f"smoke: {len(checks) - len(failed)}/{len(checks)} checks passed")
    if failed:
        print(f"failed checks: {', '.join(failed)}", file=sys.stderr)
        if server_log:
            print("--- server log tail ---", file=sys.stderr)
            print("\n".join(server_log.splitlines()[-20:]), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
