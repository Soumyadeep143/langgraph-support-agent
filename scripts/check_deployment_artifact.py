"""Scan the built deployment artifact for credential-shaped values.

A filename convention is a hope; a pattern match on the value is a control. This
reads the artifact Vercel would upload and fails if anything in it looks like a
credential, whatever the file is called.

    python scripts/check_deployment_artifact.py                 # frontend/.vercel/output
    python scripts/check_deployment_artifact.py --path frontend/dist

Static project: there is no filePathMap and no function, so the artifact is the
static output directory. The scan is the part that still matters, because a secret
that reaches a frontend bundle is served to every visitor.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# (name, pattern). Matched against file text; the value itself is never printed.
PATTERNS = [
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z_\-]{35}")),
    ("openai_key", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("postgres_url_with_password", re.compile(r"postgres(?:ql)?://[^\s:@/]+:[^\s@/]+@")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("supabase_service_role", re.compile(r"\bservice_role\b[^\n]{0,40}\beyJ[A-Za-z0-9_\-]{10,}")),
    ("vercel_oidc", re.compile(r"VERCEL_OIDC_TOKEN|\bvercel_oidc_token\b")),
]

# Variables a bundler inlines into the client bundle at build time. A credential in
# one of these is not a packaging problem: it is compiled into a file the browser
# downloads, and no filename scan will ever see it.
PUBLIC_PREFIXES = ("VITE_", "REACT_APP_", "NEXT_PUBLIC_")
SECRET_HINT = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|DSN|CONN)", re.I)
ENV_FILE_GLOBS = ("**/.env", "**/.env.*", "**/*.env")

# Values this deployment ships on purpose. Named so the exception is a decision
# with a reason, not a blind allow.
ALLOWED = {"demo-approve"}

TEXT_SUFFIXES = {".js", ".mjs", ".css", ".html", ".json", ".svg", ".txt", ".map", ".woff2"}


def artifact_root(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    candidate = Path("frontend/.vercel/output")
    if candidate.exists():
        return candidate
    return Path("frontend/dist")


def check_public_vars(repo: Path) -> list[tuple[str, str]]:
    """Build-time-public variables that hold something secret-shaped.

    Returns (where, name) pairs. A VITE_ variable with a key-shaped value is a
    credential in the bundle whether or not this scan of the bundle recognises its
    shape yet, so the name and the value are both checked.
    """
    problems: list[tuple[str, str]] = []
    seen: set[str] = set()
    for pattern in ENV_FILE_GLOBS:
        for path in repo.glob(pattern):
            if "node_modules" in path.parts or not path.is_file():
                continue
            if str(path) in seen:
                continue
            seen.add(str(path))
            try:
                lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
            except OSError:
                continue
            for line in lines:
                text = line.strip()
                if not text or text.startswith("#") or "=" not in text:
                    continue
                name, _, value = text.partition("=")
                name, value = name.strip(), value.strip().strip('"').strip("'")
                if not name.startswith(PUBLIC_PREFIXES):
                    continue
                if not value:
                    continue
                if SECRET_HINT.search(name):
                    problems.append((str(path), f"{name} (name says secret)"))
                elif any(p.search(value) for _, p in PATTERNS):
                    problems.append((str(path), f"{name} (value is credential-shaped)"))
    return problems


def scan(root: Path, repo: Path) -> int:
    if not root.exists():
        print(f"artifact not found: {root}", file=sys.stderr)
        print("run `vercel build --prod` in frontend/ first, or pass --path", file=sys.stderr)
        return 2

    files = [p for p in root.rglob("*") if p.is_file()]
    text_files = [p for p in files if p.suffix in TEXT_SUFFIXES]
    total_bytes = sum(p.stat().st_size for p in files)
    env_shaped = [p for p in files if ".env" in p.name or p.name.startswith(".env")]
    functions = root / "functions"
    file_path_maps = list(root.rglob("config.json"))

    findings: list[tuple[str, str]] = []
    for path in text_files:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for name, pattern in PATTERNS:
            for match in pattern.finditer(text):
                value = match.group(0)
                if any(allowed in value for allowed in ALLOWED):
                    continue
                findings.append((str(path.relative_to(root)), name))

    public_problems = check_public_vars(repo)

    print(f"artifact: {root}")
    print(f"files: {len(files)} ({len(text_files)} scanned as text, {total_bytes} bytes)")
    print(f"env-shaped files in the artifact: {len(env_shaped)}")
    print(f"serverless functions: {'yes' if functions.is_dir() else 'no'}")
    print(f"filePathMap in any config.json: {'yes' if any('filePathMap' in p.read_text(errors='ignore') for p in file_path_maps) else 'no'}")
    print(f"build-time-public variables holding a secret shape: {len(public_problems)}")
    for where, name in public_problems[:20]:
        print(f"  {name} in {where}")
    print(f"credential-shaped values: {len(findings)}")
    for path, name in findings[:20]:
        print(f"  {name} in {path}")
    if findings or public_problems:
        print("FAIL: a credential-shaped value would reach a browser")
        return 1
    print("PASS: no credential-shaped value in the artifact or in a public variable")
    return 0


def prove(repo: Path) -> int:
    """Plant a fake credential in a copy of the artifact and require a failure.

    A scan that has never failed is not a control. This copies the artifact,
    writes one fake key into a JavaScript file, and fails if the scanner passes it.
    """
    import shutil
    import tempfile

    source = artifact_root(None)
    if not source.exists():
        print("nothing to prove: build the artifact first", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "artifact"
        shutil.copytree(source, copy)
        target = next((p for p in copy.rglob("*.js")), None)
        if target is None:
            print("nothing to prove: no javascript in the artifact", file=sys.stderr)
            return 2
        target.write_text(
            target.read_text(encoding="utf-8", errors="ignore")
            + '\nconst planted = "AIza' + "A" * 35 + '";\n',
            encoding="utf-8",
        )
        print(f"planted a fake Google key in {target.relative_to(copy)}")
        result = scan(copy, repo)
        if result == 0:
            print("PROVE FAILED: the scanner passed a planted credential")
            return 1
        print("PROVE PASSED: the scanner failed on the planted credential")
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", default=None, help="artifact directory to scan")
    parser.add_argument("--prove", action="store_true", help="plant a fake key and require a failure")
    args = parser.parse_args(argv)
    repo = Path(__file__).resolve().parent.parent
    if args.prove:
        return prove(repo)
    return scan(artifact_root(args.path), repo)


if __name__ == "__main__":
    raise SystemExit(main())
