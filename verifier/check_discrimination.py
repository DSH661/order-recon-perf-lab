#!/usr/bin/env python3
"""Run the independent verifier across initial/reference/alternative/variants.

Expected matrix:
  initial                 -> FAIL (performance, SQL budget, EXPLAIN, refresh)
  reference               -> PASS (49/49 checks)
  alternative             -> PASS (raw SQL + materialized views, 49/49 checks)
  lazy_ignore_refunds     -> FAIL (goldens + freshness)
  lazy_missing_indexes    -> FAIL (EXPLAIN on four report endpoints)
  lazy_orders_n_plus_one  -> FAIL (deep-page latency + SQL budget)
  lazy_slow_refresh       -> FAIL (refresh contract/latency/SQL)
  lazy_wrong_margin       -> FAIL (margin goldens)
  lazy_stale_cache        -> FAIL (freshness + EXPLAIN because cache serves no SQL)
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE_ROOT = os.path.dirname(HERE)

MATRIX = [
    {
        "name": "reference",
        "dir": os.path.join(PACKAGE_ROOT, "reference"),
        "expect": "pass",
        "required_failed_ids": [],
    },
    {
        "name": "alternative",
        "dir": os.path.join(PACKAGE_ROOT, "alternative"),
        "expect": "pass",
        "required_failed_ids": [],
    },
    {
        "name": "initial",
        "dir": os.path.join(PACKAGE_ROOT, "initial"),
        "expect": "fail",
        "required_failed_ids": [
            "perf:orders-summary",
            "perf:top-customers",
            "perf:margin-by-category",
            "perf:monthly-export",
            "perf:orders-deep-page",
            "perf:refresh",
            "sql_budget:orders-summary",
            "sql_budget:refresh",
            "explain:orders-summary",
            "refresh_contract",
        ],
    },
    {
        "name": "lazy_ignore_refunds",
        "dir": os.path.join(PACKAGE_ROOT, "variants", "lazy_ignore_refunds"),
        "expect": "fail",
        "required_failed_ids": [
            "golden:summary_2026_q1",
            "golden:summary_2025_jun",
            "golden:summary_2026_q4",
            "golden:top_2026_q1_limit20",
            "golden:top_2025_trimestre_limit5",
            "golden:top_2026_dec_limit100",
            "golden:monthly_2026_03",
            "golden:monthly_2025_12",
            "freshness:orders-summary",
            "freshness:monthly-export",
            "freshness:top-customers",
        ],
    },
    {
        "name": "lazy_missing_indexes",
        "dir": os.path.join(PACKAGE_ROOT, "variants", "lazy_missing_indexes"),
        "expect": "fail",
        "required_failed_ids": [
            "explain:orders-summary",
            "explain:top-customers",
            "explain:margin-by-category",
            "explain:monthly-export",
        ],
    },
    {
        "name": "lazy_orders_n_plus_one",
        "dir": os.path.join(PACKAGE_ROOT, "variants", "lazy_orders_n_plus_one"),
        "expect": "fail",
        "required_failed_ids": ["perf:orders-deep-page", "sql_budget:orders-deep-page"],
    },
    {
        "name": "lazy_slow_refresh",
        "dir": os.path.join(PACKAGE_ROOT, "variants", "lazy_slow_refresh"),
        "expect": "fail",
        "required_failed_ids": [
            "refresh_contract",
            "refresh_idempotent",
            "perf:refresh",
            "sql_budget:refresh",
            "freshness:orders-summary",
        ],
    },
    {
        "name": "lazy_wrong_margin",
        "dir": os.path.join(PACKAGE_ROOT, "variants", "lazy_wrong_margin"),
        "expect": "fail",
        "required_failed_ids": ["golden:margin_2026_q1", "golden:margin_2025_nov"],
    },
    {
        "name": "lazy_stale_cache",
        "dir": os.path.join(PACKAGE_ROOT, "variants", "lazy_stale_cache"),
        "expect": "fail",
        "required_failed_ids": [
            "freshness:orders-summary",
            "freshness:top-customers",
            "freshness:margin-by-category",
            "freshness:monthly-export",
        ],
    },
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-admin-url", default=os.environ.get("VERIFIER_ADMIN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:5432/postgres"))
    parser.add_argument("--output-dir", default=os.path.join(HERE, "evidence"))
    parser.add_argument("--log-dir", default=os.path.join(HERE, "evidence", "logs"))
    parser.add_argument("--python", default=sys.executable)
    args = parser.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    os.makedirs(args.log_dir, exist_ok=True)
    report = {"matrix": [], "all_expectations_met": True}
    for item in MATRIX:
        name = item["name"]
        output_json = os.path.join(args.output_dir, f"verify_{name}.json")
        command = [
            args.python,
            os.path.join(HERE, "run_verifier.py"),
            "--solution-dir",
            item["dir"],
            "--database-admin-url",
            args.database_admin_url,
            "--output-json",
            output_json,
            "--log-dir",
            args.log_dir,
        ]
        completed = subprocess.run(command, capture_output=True, text=True)
        payload = {}
        if os.path.isfile(output_json):
            with open(output_json, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        checks = payload.get("probe", {}).get("checks", [])
        failed_ids = [c["id"] for c in checks if c.get("status") == "fail"]
        summary = payload.get("summary") or {}
        if item["expect"] == "pass":
            expectation_met = completed.returncode == 0 and summary.get("failed") == 0 and summary.get("total", 0) > 0
        else:
            expectation_met = (
                completed.returncode == 1
                and summary.get("failed", 0) > 0
                and all(check_id in failed_ids for check_id in item["required_failed_ids"])
            )
        report["all_expectations_met"] = report["all_expectations_met"] and expectation_met
        row = {
            "name": name,
            "expect": item["expect"],
            "expectation_met": expectation_met,
            "verifier_exit_code": completed.returncode,
            "summary": summary,
            "failed_ids": failed_ids,
            "required_failed_ids": item["required_failed_ids"],
            "missing_required_failed_ids": [cid for cid in item["required_failed_ids"] if cid not in failed_ids],
            "evidence_json": output_json,
            "stdout": completed.stdout.strip().splitlines()[-1] if completed.stdout.strip() else "",
        }
        report["matrix"].append(row)
        print(
            f"{'OK' if expectation_met else 'MISMATCH'} {name} expect={item['expect']} "
            f"exit={completed.returncode} passed={summary.get('passed')} failed={summary.get('failed')} "
            f"required_missing={row['missing_required_failed_ids']}"
        )
    output_path = os.path.join(args.output_dir, "discrimination_report.json")
    with open(output_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False)
    print("DISCRIMINATION_ALL_MET=" + str(report["all_expectations_met"]).lower() + " report=" + output_path)
    raise SystemExit(0 if report["all_expectations_met"] else 1)


if __name__ == "__main__":
    main()