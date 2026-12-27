#!/usr/bin/env python3
"""Static package QA for the order-recon-perf-lab delivery bundle.

Verifies required files, manifest hashes, golden integrity, absence of secrets
and absence of build/runtime junk.  Returns exit code 0 only if all checks pass.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_FILES = [
    "README.md",
    "TASK.md",
    "LICENSE",
    "SOURCES.md",
    "THIRD-PARTY.md",
    "UNIQUENESS.md",
    "rubric.json",
    "MANIFEST.sha256",
    "requirements.txt",
    "requirements-native.txt",
    "Dockerfile",
    "docker-compose.yml",
    "Makefile",
    "initial/manage.py",
    "initial/pytest.ini",
    "initial/ledger/settings.py",
    "initial/ledger/models.py",
    "initial/ledger/reporting.py",
    "initial/ledger/views.py",
    "initial/ledger/serializers.py",
    "initial/ledger/middleware.py",
    "initial/ledger/urls.py",
    "initial/ledger/wsgi.py",
    "initial/ledger/migrations/0001_initial.py",
    "initial/ledger/management/commands/seed_data.py",
    "initial/ledger/management/commands/serve_bench.py",
    "initial/ledger/tests/test_api.py",
    "reference/manage.py",
    "reference/ledger/reporting.py",
    "reference/ledger/views.py",
    "reference/ledger/models.py",
    "reference/ledger/migrations/0002_order_led_order_created_status_idx_and_more.py",
    "alternative/manage.py",
    "alternative/ledger/reporting.py",
    "alternative/ledger/views.py",
    "alternative/ledger/migrations/0002_materialized_views.py",
    "verifier/run_verifier.py",
    "verifier/probe_checks.py",
    "verifier/query_probe.py",
    "verifier/refresh_call.py",
    "verifier/check_discrimination.py",
    "verifier/README.md",
    "verifier/goldens/goldens.json",
    "verifier/evidence/verify_reference.json",
    "verifier/evidence/verify_alternative.json",
    "verifier/evidence/verify_initial.json",
    "verifier/evidence/bench_reference.json",
    "verifier/evidence/bench_alternative.json",
    "verifier/evidence/bench_initial.json",
    "verifier/evidence/baseline_initial_refresh.json",
    "verifier/evidence/discrimination_report.json",
    "docs/baseline.md",
    "docs/repro.md",
    "docs/acceptance-mapping.md",
    "tools/bench.py",
    "tools/capture_goldens.py",
    "tools/check_package.py",
    "tools/make_manifest.py",
    "scripts/native_pg.py",
    "scripts/ensure_database.py",
    "scripts/setup_native.ps1",
    "scripts/setup_native.sh",
    "scripts/run_verifier.ps1",
    "scripts/run_verifier.sh",
]

FORBIDDEN_DIR_NAMES = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".git"}
FORBIDDEN_FILE_SUFFIXES = {".pyc", ".pyo", ".sqlite3", ".db"}
FORBIDDEN_FILE_NAMES = {".env", "agent.env", "agent-60a4073c.env", "db.sqlite3"}
SECRET_PATTERNS = [
    re.compile(r"cph_[0-9a-f]{16,}", re.I),
    re.compile(r"CLAWHUNT_API_KEY\s*=\s*\S+"),
    re.compile(r"-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----"),
]
TEXT_SUFFIXES = {".py", ".md", ".json", ".txt", ".yml", ".yaml", ".sh", ".ps1", ".toml", ".ini", ".cfg", ""}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def main() -> int:
    failures = []
    warnings = []
    info = {}

    missing = [rel for rel in REQUIRED_FILES if not (ROOT / rel).is_file()]
    if missing:
        failures.append("missing required files: " + ", ".join(missing))
    info["required_files_checked"] = len(REQUIRED_FILES)
    info["required_files_missing"] = missing

    # Junk and secret scan (skip runtime caches if any; they still fail junk check)
    junk = []
    secret_hits = []
    manifest_candidates = []
    for current, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in {".git"}]
        current_path = Path(current)
        for dirname in list(dirs):
            if dirname in FORBIDDEN_DIR_NAMES:
                junk.append(str((current_path / dirname).relative_to(ROOT)).replace("\\", "/"))
        for filename in files:
            file_path = current_path / filename
            rel = str(file_path.relative_to(ROOT)).replace("\\", "/")
            suffix = file_path.suffix.lower()
            if filename in FORBIDDEN_FILE_NAMES or suffix in FORBIDDEN_FILE_SUFFIXES:
                junk.append(rel)
            if rel != "MANIFEST.sha256":
                manifest_candidates.append(rel)
            if suffix in TEXT_SUFFIXES and file_path.stat().st_size <= 2_000_000:
                try:
                    text = file_path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    text = ""
                for pattern in SECRET_PATTERNS:
                    if pattern.search(text):
                        secret_hits.append({"file": rel, "pattern": pattern.pattern})
                        break
    if junk:
        failures.append("junk/cache/env files present: " + ", ".join(sorted(junk)[:30]))
    if secret_hits:
        failures.append("possible secret material: " + json.dumps(secret_hits[:10]))
    info["junk_files"] = sorted(junk)
    info["secret_hits"] = secret_hits
    info["files_seen"] = len(manifest_candidates)

    # Manifest verification
    manifest_path = ROOT / "MANIFEST.sha256"
    manifest = {}
    if manifest_path.is_file():
        for line_no, raw in enumerate(manifest_path.read_text(encoding="utf-8").splitlines(), start=1):
            line = raw.strip()
            if not line:
                continue
            match = re.match(r"^([0-9a-f]{64})\s+\*?(.+)$", line)
            if not match:
                failures.append(f"MANIFEST.sha256 line {line_no} malformed")
                continue
            digest, rel = match.group(1), match.group(2).strip().replace("\\", "/")
            manifest[rel] = digest
        manifest_mismatch = []
        for rel, digest in manifest.items():
            path = ROOT / rel
            if not path.is_file():
                manifest_mismatch.append({"file": rel, "issue": "listed but missing"})
            elif sha256_file(path) != digest:
                manifest_mismatch.append({"file": rel, "issue": "hash mismatch"})
        listed = set(manifest)
        present = set(manifest_candidates)
        unlisted = sorted(present - listed)
        if manifest_mismatch:
            failures.append("manifest mismatches: " + json.dumps(manifest_mismatch[:20]))
        if unlisted:
            failures.append("files not listed in MANIFEST.sha256: " + ", ".join(unlisted[:30]))
        info["manifest_entries"] = len(manifest)
        info["manifest_mismatches"] = manifest_mismatch
        info["manifest_unlisted"] = unlisted
    else:
        failures.append("MANIFEST.sha256 missing")

    # Goldens integrity
    goldens_path = ROOT / "verifier" / "goldens" / "goldens.json"
    if goldens_path.is_file():
        goldens = json.loads(goldens_path.read_text(encoding="utf-8"))
        requests = goldens.get("requests", [])
        bad = []
        names = set()
        for item in requests:
            names.add(item.get("name"))
            body = item.get("body")
            sha = hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()
            if sha != item.get("body_sha256") or item.get("status") != 200:
                bad.append(item.get("name"))
        expected_names = {
            "summary_2026_q1", "summary_2025_jun", "summary_2026_q4",
            "top_2026_q1_limit20", "top_2025_trimestre_limit5", "top_2026_dec_limit100",
            "margin_2026_q1", "margin_2025_nov", "monthly_2026_03", "monthly_2025_12",
            "orders_page1", "orders_page200",
        }
        ok = len(requests) == 12 and not bad and names == expected_names and goldens.get("dataset", {}).get("seed") == 20260317
        if not ok:
            failures.append(f"goldens integrity failed: count={len(requests)} bad={bad} names_ok={names == expected_names}")
        info["goldens_ok"] = ok
        info["goldens_count"] = len(requests)
        info["goldens_bad"] = bad

    # Initial workspace must be the buggy baseline (no materialized-view hooks)
    initial_reporting = (ROOT / "initial" / "ledger" / "reporting.py").read_text(encoding="utf-8") if (ROOT / "initial" / "ledger" / "reporting.py").is_file() else ""
    initial_seed = (ROOT / "initial" / "ledger" / "management" / "commands" / "seed_data.py").read_text(encoding="utf-8") if (ROOT / "initial" / "ledger" / "management" / "commands" / "seed_data.py").is_file() else ""
    baseline_markers = {
        "no_mv_in_initial_reporting": "mv_order_facts" not in initial_reporting,
        "no_mv_in_initial_seed": "mv_order_facts" not in initial_seed,
        "initial_has_python_loop_refresh": "get_or_create(" in initial_reporting,
        "initial_has_no_index_migration": not any(p.name.startswith("0002") for p in (ROOT / "initial" / "ledger" / "migrations").glob("*.py")),
        "reference_has_index_migration": (ROOT / "reference" / "ledger" / "migrations" / "0002_order_led_order_created_status_idx_and_more.py").is_file(),
        "alternative_has_mv_migration": (ROOT / "alternative" / "ledger" / "migrations" / "0002_materialized_views.py").is_file(),
    }
    bad_markers = [k for k, v in baseline_markers.items() if not v]
    if bad_markers:
        failures.append("baseline structure markers failed: " + ", ".join(bad_markers))
    info["structure_markers"] = baseline_markers

    # Evidence summaries
    for name in ["reference", "alternative", "initial"]:
        path = ROOT / "verifier" / "evidence" / f"verify_{name}.json"
        if path.is_file():
            payload = json.loads(path.read_text(encoding="utf-8"))
            summary = payload.get("summary") or {}
            info[f"verify_{name}"] = {"summary": summary, "database_dropped": payload.get("database", {}).get("dropped")}
    disc_path = ROOT / "verifier" / "evidence" / "discrimination_report.json"
    if disc_path.is_file():
        disc = json.loads(disc_path.read_text(encoding="utf-8"))
        info["discrimination_all_met"] = disc.get("all_expectations_met")
        if disc.get("all_expectations_met") is not True:
            failures.append("discrimination_report.json does not show all expectations met")
    else:
        failures.append("discrimination_report.json missing")

    info["failures"] = failures
    info["warnings"] = warnings
    print(json.dumps(info, indent=2, ensure_ascii=False))
    print("PACKAGE_CHECK=" + ("PASS" if not failures else "FAIL"))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())