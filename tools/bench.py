#!/usr/bin/env python3
"""Reproducible in-process WSGI benchmark for the order-recon performance task.

Measures warm p50/p95 latency, SQL statement counts (via execute_wrapper, not
Django's truncated query log), and 8-thread x 20-request concurrency for the
four report endpoints + deep pagination + refresh.

Usage:
  python tools/bench.py --project-dir reference --database-url postgresql://... \
      --label reference --output verifier/evidence/bench_reference.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ENDPOINTS = [
    ("orders-summary", "/api/reports/orders-summary/?date_from=2026-01-01&date_to=2026-03-31"),
    ("top-customers", "/api/reports/top-customers/?limit=20&date_from=2026-01-01&date_to=2026-03-31"),
    ("margin-by-category", "/api/reports/margin-by-category/?date_from=2026-01-01&date_to=2026-03-31"),
    ("monthly-export", "/api/reports/monthly-export/?year=2026&month=3"),
    ("orders-deep-page", "/api/orders/?page=200&page_size=100"),
]


def percentile(samples, pct):
    if not samples:
        return None
    ordered = sorted(samples)
    idx = max(0, min(len(ordered) - 1, math.ceil(pct * len(ordered)) - 1))
    return round(ordered[idx], 3)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-dir", required=True)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    parser.add_argument("--label", default=None)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--samples", type=int, default=20)
    parser.add_argument("--skip-refresh", action="store_true")
    parser.add_argument("--skip-concurrency", action="store_true")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    if not args.database_url:
        raise SystemExit("DATABASE_URL or --database-url is required")
    project_dir = str(Path(args.project_dir).resolve())
    label = args.label or os.path.basename(project_dir.rstrip("/\\"))
    sys.path.insert(0, project_dir)
    os.environ["DJANGO_SETTINGS_MODULE"] = "ledger.settings"
    os.environ["DATABASE_URL"] = args.database_url

    import django

    django.setup()
    import psycopg
    from django.db import close_old_connections, connection
    from django.test import Client

    def call(method, path):
        counter = [0]

        def wrapper(execute, sql, params, many, context):
            counter[0] += 1
            return execute(sql, params, many, context)

        started = time.perf_counter()
        with connection.execute_wrapper(wrapper):
            client = Client(raise_request_exception=False)
            response = client.post(path) if method == "POST" else client.get(path)
        elapsed = (time.perf_counter() - started) * 1000.0
        return {
            "status": response.status_code,
            "ms": elapsed,
            "sql_count": counter[0],
            "bytes": len(response.content),
            "header": response.get("X-DB-Query-Count"),
        }

    with connection.cursor() as cursor:
        cursor.execute("SELECT version(), current_database()")
        pg_version, db_name = cursor.fetchone()

    report = {
        "label": label,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "django": django.get_version(),
            "psycopg": psycopg.__version__,
            "postgresql": pg_version,
            "database": db_name,
            "warmup": args.warmup,
            "samples": args.samples,
        },
        "endpoints": {},
        "concurrency": None,
    }

    for name, url in ENDPOINTS:
        for _ in range(args.warmup):
            warm = call("GET", url)
            if warm["status"] != 200:
                break
        samples = []
        sql_counts = []
        bytes_list = []
        statuses = []
        for _ in range(args.samples):
            row = call("GET", url)
            statuses.append(row["status"])
            samples.append(row["ms"])
            sql_counts.append(row["sql_count"])
            bytes_list.append(row["bytes"])
        report["endpoints"][name] = {
            "method": "GET",
            "url": url,
            "status_counts": {str(s): statuses.count(s) for s in sorted(set(statuses))},
            "samples": len(samples),
            "min_ms": round(min(samples), 3),
            "median_ms": round(statistics.median(samples), 3),
            "p95_ms": percentile(samples, 0.95),
            "max_ms": round(max(samples), 3),
            "sql_count_min": min(sql_counts),
            "sql_count_max": max(sql_counts),
            "response_bytes": min(bytes_list),
            "raw_samples_ms": [round(x, 3) for x in samples],
        }
        print(
            f"{label:12s} {name:20s} n={len(samples):2d} median={report['endpoints'][name]['median_ms']:8.2f}ms "
            f"p95={report['endpoints'][name]['p95_ms']:8.2f}ms sql={min(sql_counts)}..{max(sql_counts)}"
        )

    if not args.skip_refresh:
        refresh_runs = []
        for _ in range(3):
            run = call("POST", "/api/reports/refresh/")
            refresh_runs.append(run)
        report["endpoints"]["refresh"] = {
            "method": "POST",
            "url": "/api/reports/refresh/",
            "runs": [round(r["ms"], 3) for r in refresh_runs],
            "median_ms": round(statistics.median([r["ms"] for r in refresh_runs]), 3),
            "max_ms": round(max(r["ms"] for r in refresh_runs), 3),
            "sql_counts": [r["sql_count"] for r in refresh_runs],
            "statuses": [r["status"] for r in refresh_runs],
        }
        print(
            f"{label:12s} {'refresh':20s} runs={len(refresh_runs)} median={report['endpoints']['refresh']['median_ms']:.2f}ms "
            f"max={report['endpoints']['refresh']['max_ms']:.2f}ms sql={report['endpoints']['refresh']['sql_counts']}"
        )

    if not args.skip_concurrency:
        report_urls = [url for _, url in ENDPOINTS[:4]]

        def worker(index):
            close_old_connections()
            client = Client(raise_request_exception=False)
            rows = []
            errors = []
            for i in range(20):
                url = report_urls[(index * 20 + i) % len(report_urls)]
                started = time.perf_counter()
                try:
                    response = client.get(url)
                    rows.append({"status": response.status_code, "ms": (time.perf_counter() - started) * 1000.0})
                except Exception as exc:
                    errors.append(f"{type(exc).__name__}: {exc}")
            close_old_connections()
            return rows, errors

        started = time.perf_counter()
        rows = []
        errors = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            for part_rows, part_errors in pool.map(worker, range(8)):
                rows.extend(part_rows)
                errors.extend(part_errors)
        wall_ms = round((time.perf_counter() - started) * 1000.0, 3)
        latencies = [row["ms"] for row in rows if row["status"] == 200]
        report["concurrency"] = {
            "threads": 8,
            "requests_per_thread": 20,
            "total_requests": 160,
            "status_200": sum(1 for row in rows if row["status"] == 200),
            "errors": errors,
            "p50_ms": percentile(latencies, 0.50),
            "p95_ms": percentile(latencies, 0.95),
            "max_ms": round(max(latencies), 3) if latencies else None,
            "wall_ms": wall_ms,
        }
        print(
            f"{label:12s} {'concurrency':20s} 200={report['concurrency']['status_200']}/160 "
            f"p95={report['concurrency']['p95_ms']}ms max={report['concurrency']['max_ms']}ms wall={wall_ms}ms"
        )

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())