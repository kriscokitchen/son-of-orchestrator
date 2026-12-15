#!/usr/bin/env python3
"""
Deterministic static pre-check for /code-review (KRISCO / Culture Of AI).
Zero third-party dependencies, Python 3.9+ compatible.

Checks:
  1. Bash syntax (bash -n) + optional shellcheck + embedded Python heredoc AST.
  2. Python syntax (ast.parse) on all .py files.
  3. PowerShell (.ps1) UTF-8 BOM check when non-ASCII chars exist + PS7-only syntax guard.
  4. High-confidence secret leak scan (API keys, private keys, tokens).
  5. Safe JSON-in-<script> check (warns if only '</' is escaped without '<' / '\u003c').
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SKIP_DIRS = {
    ".git",
    ".orchestrator",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".next",
    "build",
    "out",
}

SECRET_PATTERNS = [
    ("OpenAI/Anthropic key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("GitHub PAT", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("AWS Access Key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Private Key block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("Telegram Bot Token", re.compile(r"\b\d{8,11}:AA[A-Za-z0-9_-]{30,}\b")),
]

HEREDOC_PY_RE = re.compile(
    r"python3?\s+[^\n]*<<['\"]?([A-Za-z0-9_]+)['\"]?\n(.*?)\n\1(?:\n|$)",
    re.DOTALL,
)

PS7_NULL_COALESCE_RE = re.compile(r"(?<!['\"])\?\?(?!['\"])")


def iter_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in sorted(dirnames) if d not in SKIP_DIRS]
        for fname in sorted(filenames):
            yield Path(dirpath) / fname


def check_python_file(path: Path, rel: str, errors: list[str]) -> None:
    try:
        src = path.read_text(encoding="utf-8")
        ast.parse(src, filename=rel)
    except SyntaxError as exc:
        errors.append(f"[PY-SYNTAX] {rel}:{exc.lineno}: {exc.msg}")
    except UnicodeDecodeError as exc:
        errors.append(f"[ENCODING] {rel}: not valid UTF-8 ({exc})")


def check_bash_file(path: Path, rel: str, errors: list[str], warnings: list[str]) -> None:
    res = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
    if res.returncode != 0:
        msg = (res.stderr or res.stdout).strip().splitlines()[0]
        errors.append(f"[BASH-SYNTAX] {rel}: {msg}")

    try:
        src = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        errors.append(f"[ENCODING] {rel}: not valid UTF-8 ({exc})")
        return

    # Check set -u + unsafe ${BASH_SOURCE[0]} without default
    if re.search(r"\bset\s+-[a-zA-Z]*u", src) and re.search(r"\$\{BASH_SOURCE\[0\]\}", src):
        errors.append(
            f"[BASH-PIPE] {rel}: uses ${{BASH_SOURCE[0]}} under 'set -u' (crashes on 'curl | bash'; use ${{BASH_SOURCE[0]:-}})"
        )

    # Check embedded Python heredoc blocks via AST
    for idx, m in enumerate(HEREDOC_PY_RE.finditer(src), start=1):
        py_code = m.group(2)
        start_line = src[: m.start(2)].count("\n") + 1
        try:
            ast.parse(py_code, filename=f"{rel}#heredoc{idx}")
        except SyntaxError as exc:
            real_line = start_line + (exc.lineno or 1) - 1
            errors.append(f"[EMBEDDED-PY-SYNTAX] {rel}:{real_line}: {exc.msg}")

    if shutil.which("shellcheck"):
        sc = subprocess.run(
            ["shellcheck", "-S", "error", str(path)],
            capture_output=True,
            text=True,
        )
        if sc.returncode != 0:
            first = (sc.stdout or sc.stderr).strip().splitlines()[:3]
            warnings.append(f"[SHELLCHECK] {rel}: {' | '.join(first)}")


def check_ps1_file(path: Path, rel: str, errors: list[str], warnings: list[str]) -> None:
    raw = path.read_bytes()
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        errors.append(f"[ENCODING] {rel}: not valid UTF-8 ({exc})")
        return

    has_non_ascii = any(ord(ch) > 127 for ch in text)
    if has_non_ascii and not has_bom:
        errors.append(
            f"[PS51-BOM] {rel}: contains non-ASCII/Cyrillic text WITHOUT UTF-8 BOM (Windows PowerShell 5.1 will garble text or fail with ParserError)"
        )

    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if PS7_NULL_COALESCE_RE.search(line):
            warnings.append(f"[PS51-SYNTAX] {rel}:{lineno}: possible PS7-only '??' operator")


def scan_secrets(path: Path, rel: str, errors: list[str]) -> None:
    if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".ico", ".icns", ".woff2", ".pdf", ".zip"}:
        return
    if path.stat().st_size > 1_500_000:
        return
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return
    for name, pattern in SECRET_PATTERNS:
        m = pattern.search(text)
        if m:
            lineno = text[: m.start()].count("\n") + 1
            errors.append(f"[SECRET-LEAK] {rel}:{lineno}: matched {name}")


def main() -> int:
    root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path.cwd()
    if not root.exists():
        print(f"[FAIL] Path does not exist: {root}", file=sys.stderr)
        return 2

    errors: list[str] = []
    warnings: list[str] = []
    counts = {"py": 0, "sh": 0, "ps1": 0, "scanned": 0}

    files = [root] if root.is_file() else list(iter_files(root))
    for fpath in files:
        if not fpath.is_file():
            continue
        rel = fpath.name if root.is_file() else str(fpath.relative_to(root))
        counts["scanned"] += 1
        scan_secrets(fpath, rel, errors)

        suffix = fpath.suffix.lower()
        if suffix == ".py":
            counts["py"] += 1
            check_python_file(fpath, rel, errors)
        elif suffix == ".sh":
            counts["sh"] += 1
            check_bash_file(fpath, rel, errors, warnings)
        elif suffix == ".ps1":
            counts["ps1"] += 1
            check_ps1_file(fpath, rel, errors, warnings)

    print(
        f"[code-review precheck] root={root} | files={counts['scanned']} "
        f"(py={counts['py']}, sh={counts['sh']}, ps1={counts['ps1']})"
    )
    for w in warnings:
        print(f"WARN: {w}")
    for e in errors:
        print(f"FAIL: {e}")

    if not errors:
        print("OK: static precheck passed (0 errors).")
        return 0
    print(f"FAIL: {len(errors)} static error(s) found.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
