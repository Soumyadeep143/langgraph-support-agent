#!/usr/bin/env python3
"""One command that answers "is this batch ready to ship?".

Every gate the project declares, run over the scope it declares, in the order a
release needs them:

    1. ruff check .            lint
    2. ruff format --check .   layout
    3. mypy                    strict types over support_agent, evals, scripts, tests
    4. pytest                  the suite, with the coverage floor enforced
    5. npm run build           the production artifact, rebuilt from source
    6. artifact scan + proof   no credential shape reaches a browser
    7. playwright              the console suite against the built artifact

Step 7 runs against `vite preview` serving `frontend/dist`, not a dev server, so
what passes here is what ships. The API is started on port 8000 with a throwaway
state directory and stopped afterwards, whatever happens.

    python scripts/ready.py            # every step, stop at the first failure
    python scripts/ready.py --verbose  # stream each step's output

Exits 0 only if every step passes. It prints the commit, the artifact hashes and
one row per step, so a report can quote it instead of summarising it.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
API_PORT = 8000
HEALTH_TIMEOUT_S = 40.0


def free_port(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        return sock.connect_ex(("127.0.0.1", port)) != 0


def run(step: str, command: list[str], cwd: Path, verbose: bool) -> tuple[bool, str, float]:
    """Run one command. Returns (ok, captured output, seconds)."""
    started = time.monotonic()
    print(f"== {step}", flush=True)
    if verbose:
        proc = subprocess.run(command, cwd=cwd, text=True, check=False)
        output = ""
    else:
        proc = subprocess.run(command, cwd=cwd, text=True, capture_output=True, check=False)
        output = f"{proc.stdout}{proc.stderr}"
        tail = [line for line in output.strip().splitlines() if line.strip()][-6:]
        for line in tail:
            print(f"   {line}", flush=True)
    elapsed = time.monotonic() - started
    ok = proc.returncode == 0
    if not ok and verbose:
        print(f"   FAILED with exit {proc.returncode}", flush=True)
    return ok, output, elapsed


def wait_for_health(deadline_s: float) -> bool:
    end = time.monotonic() + deadline_s
    while time.monotonic() < end:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{API_PORT}/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.5)
    return False


def artifact_hashes() -> str:
    assets = FRONTEND / "dist" / "assets"
    if not assets.is_dir():
        return "no artifact"
    wanted = sorted(
        p.name for p in assets.iterdir() if re.match(r"^(index|style)-.*\.(js|css)$", p.name)
    )
    return ", ".join(wanted) if wanted else "no index/style asset found"


def git(*args: str) -> str:
    out = subprocess.run(["git", *args], cwd=ROOT, text=True, capture_output=True, check=False)
    return out.stdout.strip()


def playwright_step(verbose: bool) -> tuple[bool, float]:
    """Run the console suite against the built artifact, with the API up."""
    if not free_port(API_PORT):
        print(f"   port {API_PORT} is already in use; stop that process first", flush=True)
        return False, 0.0
    # A previous preview leaves a command lock behind and vite refuses to start.
    shutil.rmtree(FRONTEND / "node_modules" / ".vite" / "lock", ignore_errors=True)
    env = dict(os.environ)
    env["SUPPORT_AGENT_DATA_DIR"] = str(ROOT / "data")
    started = time.monotonic()
    print("== playwright (desktop + mobile, built artifact)", flush=True)
    with tempfile.TemporaryDirectory() as state:
        env["SUPPORT_AGENT_STATE_DIR"] = state
        api = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "support_agent.api:app",
                "--port",
                str(API_PORT),
                "--host",
                "127.0.0.1",
            ],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            if not wait_for_health(HEALTH_TIMEOUT_S):
                print(f"   the API did not answer /health on port {API_PORT}", flush=True)
                return False, time.monotonic() - started
            ok, output, _ = run(
                "playwright",
                ["npx", "playwright", "test"],
                FRONTEND,
                verbose,
            )
            if not ok:
                for line in output.strip().splitlines()[-25:]:
                    print(f"   {line}", flush=True)
            return ok, time.monotonic() - started
        finally:
            api.terminate()
            try:
                api.wait(timeout=10)
            except subprocess.TimeoutExpired:
                api.kill()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verbose", action="store_true", help="stream each step's output")
    args = parser.parse_args()

    rows: list[tuple[str, bool, float]] = []
    steps: list[tuple[str, list[str], Path]] = [
        ("ruff check", [sys.executable, "-m", "ruff", "check", "."], ROOT),
        ("ruff format --check", [sys.executable, "-m", "ruff", "format", "--check", "."], ROOT),
        ("mypy (strict)", [sys.executable, "-m", "mypy"], ROOT),
        (
            "pytest (coverage floor)",
            [sys.executable, "-m", "pytest", "tests", "-q", "--cov=support_agent"],
            ROOT,
        ),
        ("build artifact", ["npm", "run", "build"], FRONTEND),
        ("artifact scan", [sys.executable, "scripts/check_deployment_artifact.py"], ROOT),
        (
            "artifact scan proof",
            [sys.executable, "scripts/check_deployment_artifact.py", "--prove"],
            ROOT,
        ),
    ]

    failed_at: str | None = None
    for name, command, cwd in steps:
        ok, _output, elapsed = run(name, command, cwd, args.verbose)
        rows.append((name, ok, elapsed))
        if not ok:
            failed_at = name
            break

    if failed_at is None:
        ok, elapsed = playwright_step(args.verbose)
        rows.append(("playwright", ok, elapsed))
        if not ok:
            failed_at = "playwright"

    print()
    print(f"commit:   {git('rev-parse', 'HEAD')}")
    print(f"artifact: {artifact_hashes()}")
    print(f"ahead of origin/main: {git('rev-list', '--count', 'origin/main..HEAD')} commit(s)")
    print()
    width = max(len(name) for name, _ok, _s in rows)
    for name, ok, elapsed in rows:
        print(f"  {name.ljust(width)}  {'PASS' if ok else 'FAIL'}  {elapsed:5.1f}s")
    print()
    if failed_at is not None:
        print(f"NOT READY: {failed_at} failed")
        return 1
    print("READY: every declared gate passed on the artifact this commit builds")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
