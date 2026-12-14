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
]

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


def scan(root: Path) -> int:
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

    print(f"artifact: {root}")
    print(f"files: {len(files)} ({len(text_files)} scanned as text, {total_bytes} bytes)")
    print(f"env-shaped files in the artifact: {len(env_shaped)}")
    print(f"serverless functions: {'yes' if functions.is_dir() else 'no'}")
    print(f"filePathMap in any config.json: {'yes' if any('filePathMap' in p.read_text(errors='ignore') for p in file_path_maps) else 'no'}")
    print(f"credential-shaped values: {len(findings)}")
    for path, name in findings[:20]:
        print(f"  {name} in {path}")
    if findings:
        print("FAIL: a credential-shaped value is in the artifact")
        return 1
    print("PASS: no credential-shaped value in the artifact")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", default=None, help="artifact directory to scan")
    args = parser.parse_args(argv)
    return scan(artifact_root(args.path))


if __name__ == "__main__":
    raise SystemExit(main())
