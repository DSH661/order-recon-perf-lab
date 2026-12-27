#!/usr/bin/env python3
"""Regenerate MANIFEST.sha256 for the delivery bundle (excluding itself)."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXCLUDED_DIRS = {".git", ".venv", ".venv-native", ".native", "__pycache__", ".pytest_cache", ".mypy_cache"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    entries = []
    for current, dirs, files in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_DIRS)
        for filename in sorted(files):
            path = Path(current) / filename
            rel = path.relative_to(ROOT).as_posix()
            if rel == "MANIFEST.sha256" or filename.endswith((".pyc", ".pyo")):
                continue
            entries.append((rel, sha256_file(path)))
    entries.sort(key=lambda item: item[0])
    manifest = "".join(f"{digest}  {rel}\n" for rel, digest in entries)
    (ROOT / "MANIFEST.sha256").write_text(manifest, encoding="utf-8", newline="\n")
    print(f"wrote MANIFEST.sha256 with {len(entries)} entries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())