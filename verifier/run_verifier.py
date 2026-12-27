#!/usr/bin/env python3
"""Independent verifier orchestrator for the order-recon performance task.

Steps:
  1. create an isolated PostgreSQL database from an admin DSN
  2. run the candidate workspace's migrations and deterministic seed (fixed seed)
  3. run probe_checks.py in a subprocess inside the candidate Django project
  4. merge and write a machine-readable report, then drop the database
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE_ROOT = os.path.dirname(HERE)
SEED = 20260317
EXPECTED_SEED_SUMMARY = {
    "categories": 24,
    "customers": 8000,
    "order_items": 150000,
    "orders": 50000,
    "payments": 60000,
    "products": 240,
    "refunds": 12000,
    "seed": SEED,
}


def sanitize(text: str, secrets=()) -> str:
    if not text:
        return ""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "<DATABASE_URL_REDACTED>")
    text = re.sub(r"postgres(?:ql)?(?:\+psycopg)?://[^\s'\"]+", "postgresql://<redacted>", text)
    return text


def database_url_for(base_url: str, dbname: str) -> str:
    parts = urlsplit(base_url)
    return urlunsplit((parts.scheme, parts.netloc, "/" + dbname, parts.query, parts.fragment))


def run_command(command, cwd, env, timeout, log_path=None):
    started = time.perf_counter()
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        result = {
            "returncode": completed.returncode,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "stdout": completed.stdout,
            "stderr": completed.stderr,
        }
    except subprocess.TimeoutExpired as exc:
        result = {
            "returncode": None,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "stdout": exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""),
            "stderr": exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""),
            "timeout": True,
        }
    if log_path:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, "w", encoding="utf-8") as handle:
            handle.write(f"$ {' '.join(command)}\n")
            handle.write(f"exit_code={result['returncode']} elapsed_ms={result['elapsed_ms']}\n")
            handle.write("\n--- stdout ---\n")
            handle.write(result["stdout"])
            handle.write("\n--- stderr ---\n")
            handle.write(result["stderr"])
    return result


def main():
    parser = argparse.ArgumentParser(description="Run the independent verifier against one candidate workspace.")
    parser.add_argument("--solution-dir", required=True, help="Candidate workspace directory containing manage.py")
    parser.add_argument("--goldens", default=os.path.join(HERE, "goldens", "goldens.json"))
    parser.add_argument(
        "--database-admin-url",
        default=os.environ.get("VERIFIER_ADMIN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:5432/postgres"),
        help="Admin PostgreSQL DSN (default from VERIFIER_ADMIN_DATABASE_URL)",
    )
    parser.add_argument("--database-name", default=None)
    parser.add_argument("--keep-database", action="store_true")
    parser.add_argument("--output-json", default=os.path.join(HERE, "evidence", "verify_result.json"))
    parser.add_argument("--log-dir", default=None)
    parser.add_argument("--seed-timeout", type=int, default=180)
    parser.add_argument("--probe-timeout", type=int, default=420)
    args = parser.parse_args()

    import psycopg

    solution_dir = os.path.abspath(args.solution_dir)
    solution_name = os.path.basename(solution_dir.rstrip("/\\"))
    goldens_path = os.path.abspath(args.goldens)
    output_path = os.path.abspath(args.output_json)
    admin_url = args.database_admin_url
    log_dir = os.path.abspath(args.log_dir) if args.log_dir else None
    secrets = [admin_url]

    started_at = datetime.now(timezone.utc)
    run_started = time.perf_counter()

    if not os.path.isfile(os.path.join(solution_dir, "manage.py")):
        raise SystemExit(f"solution directory does not contain manage.py: {solution_dir}")
    if not os.path.isfile(goldens_path):
        raise SystemExit(f"goldens file not found: {goldens_path}")

    safe_name = re.sub(r"[^a-z0-9_]+", "_", solution_name.lower())[:24] or "solution"
    db_name = args.database_name or f"verify_{safe_name}_{uuid.uuid4().hex[:8]}"
    if not re.fullmatch(r"[A-Za-z0-9_]+", db_name) or len(db_name) > 60:
        raise SystemExit(f"invalid database name: {db_name}")
    verify_url = database_url_for(admin_url, db_name)
    secrets.append(verify_url)

    result = {
        "verifier": "order-recon-perf-lab verifier orchestrator v1.0",
        "solution_dir": solution_dir,
        "solution_name": solution_name,
        "started_at_utc": started_at.isoformat(),
        "database": {"name": db_name, "created": False, "dropped": False},
        "seed": SEED,
        "steps": {},
        "probe": None,
        "summary": None,
    }

    created = False
    probe_failed_message = None
    try:
        # --- create isolated database
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
                (db_name,),
            )
            conn.execute(f'DROP DATABASE IF EXISTS "{db_name}"')
            conn.execute(f'CREATE DATABASE "{db_name}"')
            created = True
            result["database"]["created"] = True

        env = os.environ.copy()
        env["DJANGO_SETTINGS_MODULE"] = "ledger.settings"
        env["DATABASE_URL"] = verify_url
        env["PYTHONUNBUFFERED"] = "1"

        # --- migrate
        migrate = run_command(
            [sys.executable, "manage.py", "migrate", "--noinput"],
            cwd=solution_dir,
            env=env,
            timeout=120,
            log_path=os.path.join(log_dir, f"{safe_name}_migrate.log") if log_dir else None,
        )
        result["steps"]["migrate"] = {
            "returncode": migrate["returncode"],
            "elapsed_ms": migrate["elapsed_ms"],
            "timeout": migrate.get("timeout", False),
            "stdout_tail": sanitize(migrate["stdout"][-1200:], secrets),
            "stderr_tail": sanitize(migrate["stderr"][-1200:], secrets),
        }
        if migrate["returncode"] != 0:
            raise RuntimeError("migration failed")

        # --- seed
        seed = run_command(
            [sys.executable, "manage.py", "seed_data", "--seed", str(SEED)],
            cwd=solution_dir,
            env=env,
            timeout=args.seed_timeout,
            log_path=os.path.join(log_dir, f"{safe_name}_seed.log") if log_dir else None,
        )
        seed_summary = None
        for line in seed["stdout"].splitlines():
            if line.startswith("SEED_SUMMARY="):
                try:
                    seed_summary = json.loads(line.split("=", 1)[1])
                except json.JSONDecodeError:
                    seed_summary = None
        result["steps"]["seed"] = {
            "returncode": seed["returncode"],
            "elapsed_ms": seed["elapsed_ms"],
            "timeout": seed.get("timeout", False),
            "seed_summary": seed_summary,
            "seed_summary_matches_expected": seed_summary == EXPECTED_SEED_SUMMARY,
            "stdout_tail": sanitize(seed["stdout"][-1200:], secrets),
            "stderr_tail": sanitize(seed["stderr"][-1200:], secrets),
        }
        if seed["returncode"] != 0 or seed_summary != EXPECTED_SEED_SUMMARY:
            raise RuntimeError("seed failed or SEED_SUMMARY mismatch")

        # --- run probe
        fd, probe_json = tempfile_path()
        probe_log = os.path.join(log_dir, f"{safe_name}_probe.log") if log_dir else None
        probe = run_command(
            [
                sys.executable,
                os.path.join(HERE, "probe_checks.py"),
                "--solution-dir",
                solution_dir,
                "--goldens",
                goldens_path,
                "--output",
                probe_json,
            ],
            cwd=PACKAGE_ROOT,
            env=env,
            timeout=args.probe_timeout,
            log_path=probe_log,
        )
        result["steps"]["probe"] = {
            "returncode": probe["returncode"],
            "elapsed_ms": probe["elapsed_ms"],
            "timeout": probe.get("timeout", False),
            "stdout_tail": sanitize(probe["stdout"][-3000:], secrets),
            "stderr_tail": sanitize(probe["stderr"][-3000:], secrets),
        }
        probe_payload = None
        if os.path.isfile(probe_json) and os.path.getsize(probe_json) > 0:
            with open(probe_json, "r", encoding="utf-8") as handle:
                probe_payload = json.load(handle)
        try:
            os.unlink(probe_json)
        except OSError:
            pass
        if probe_payload is None:
            raise RuntimeError("probe produced no JSON output")
        result["probe"] = probe_payload
        result["summary"] = probe_payload.get("summary")
        if probe["returncode"] != 0:
            result["probe_returncode"] = probe["returncode"]
            probe_failed_message = f"probe exited with code {probe['returncode']}"

    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if created:
            try:
                with psycopg.connect(admin_url, autocommit=True) as conn:
                    conn.execute(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
                        (db_name,),
                    )
                    if not args.keep_database:
                        conn.execute(f'DROP DATABASE IF EXISTS "{db_name}"')
                        result["database"]["dropped"] = True
            except Exception as exc:
                result["database"]["cleanup_error"] = f"{type(exc).__name__}: {exc}"

    result["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    result["total_elapsed_ms"] = round((time.perf_counter() - run_started) * 1000.0, 3)
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, ensure_ascii=False)

    summary = result.get("summary")
    if summary:
        failed_ids = [
            check["id"]
            for check in result.get("probe", {}).get("checks", [])
            if check.get("status") == "fail"
        ]
        skipped_ids = [
            check["id"]
            for check in result.get("probe", {}).get("checks", [])
            if check.get("status") == "skipped"
        ]
        print(
            "VERIFIER_SUMMARY "
            + json.dumps(
                {
                    "solution": solution_name,
                    "total": summary.get("total"),
                    "passed": summary.get("passed"),
                    "failed": summary.get("failed"),
                    "skipped": summary.get("skipped"),
                    "failed_ids": failed_ids,
                    "skipped_ids": skipped_ids,
                    "output": output_path,
                    "database_dropped": result["database"]["dropped"],
                },
                ensure_ascii=False,
            )
        )
        exit_code = 0 if summary.get("failed", 1) == 0 and not result.get("error") and not probe_failed_message else 1
    else:
        print("VERIFIER_ERROR " + json.dumps({"error": result.get("error"), "output": output_path}, ensure_ascii=False))
        exit_code = 2
    raise SystemExit(exit_code)


def tempfile_path():
    import tempfile

    fd, path = tempfile.mkstemp(prefix="verifier_probe_", suffix=".json")
    os.close(fd)
    return fd, path


if __name__ == "__main__":
    main()