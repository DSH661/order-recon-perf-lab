#!/usr/bin/env python3
"""Start (or reuse) a local PostgreSQL 16 server bundled with pgserver.

Used by scripts/setup_native.ps1 / setup_native.sh for machines without Docker
or a system PostgreSQL installation.  The server is left running after this
helper exits (pgserver cleanup_mode=None); stop it with pg_ctl or leave it as a
local development service.
"""
from __future__ import annotations

import argparse
import platform
import shutil
import sys
from pathlib import Path


def ensure_timezone_files() -> None:
    """pgserver's Windows wheel may omit the IANA timezone database.

    Django issues SET TIME ZONE 'UTC'; without the timezone files PostgreSQL
    rejects it.  Copy zoneinfo from a local Git for Windows / system location
    when available.
    """
    try:
        import pgserver
    except ImportError as exc:  # pragma: no cover
        raise SystemExit("pgserver is not installed; run: pip install -r requirements-native.txt") from exc

    pkg_dir = Path(pgserver.__file__).resolve().parent
    tz_dst = pkg_dir / "pginstall" / "share" / "postgresql" / "timezone"
    if tz_dst.exists():
        return
    candidates = [
        Path("/usr/share/zoneinfo"),
        Path(r"C:\Program Files\Git\mingw64\share\zoneinfo"),
        Path(r"C:\Program Files\Git\usr\share\zoneinfo"),
    ]
    for candidate in candidates:
        if candidate.is_dir():
            tz_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(candidate, tz_dst, dirs_exist_ok=True)
            print(f"copied timezone database from {candidate} to {tz_dst}", file=sys.stderr)
            return
    print(
        "WARNING: PostgreSQL timezone directory is missing and no zoneinfo source was found; "
        "install Git for Windows or a system tzdata package if SET TIME ZONE 'UTC' fails.",
        file=sys.stderr,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--output", default=None, help="Write the admin DSN (…/postgres) to this file")
    args = parser.parse_args()

    ensure_timezone_files()
    import pgserver

    data_dir = Path(args.data_dir).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    server = pgserver.get_server(str(data_dir), cleanup_mode=None)
    uri = server.get_uri()
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(uri + "\n", encoding="utf-8")
    print(uri)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())