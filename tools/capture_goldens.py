#!/usr/bin/env python3
"""Capture canonical golden responses from the initial workspace.

Run this only against the initial workspace and the fixed 50k-order seed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

GOLDEN_REQUESTS = [
    {
        "name": "summary_2026_q1",
        "path": "/api/reports/orders-summary/?date_from=2026-01-01&date_to=2026-03-31",
    },
    {
        "name": "summary_2025_jun",
        "path": "/api/reports/orders-summary/?date_from=2025-06-01&date_to=2025-06-30",
    },
    {
        "name": "summary_2026_q4",
        "path": "/api/reports/orders-summary/?date_from=2026-10-01&date_to=2026-12-31",
    },
    {
        "name": "top_2026_q1_limit20",
        "path": "/api/reports/top-customers/?limit=20&date_from=2026-01-01&date_to=2026-03-31",
    },
    {
        "name": "top_2025_trimestre_limit5",
        "path": "/api/reports/top-customers/?limit=5&date_from=2025-05-01&date_to=2025-07-31",
    },
    {
        "name": "top_2026_dec_limit100",
        "path": "/api/reports/top-customers/?limit=100&date_from=2026-12-01&date_to=2026-12-31",
    },
    {
        "name": "margin_2026_q1",
        "path": "/api/reports/margin-by-category/?date_from=2026-01-01&date_to=2026-03-31",
    },
    {
        "name": "margin_2025_nov",
        "path": "/api/reports/margin-by-category/?date_from=2025-11-01&date_to=2025-11-30",
    },
    {
        "name": "monthly_2026_03",
        "path": "/api/reports/monthly-export/?year=2026&month=3",
    },
    {
        "name": "monthly_2025_12",
        "path": "/api/reports/monthly-export/?year=2025&month=12",
    },
    {"name": "orders_page1", "path": "/api/orders/?page=1&page_size=25"},
    {"name": "orders_page200", "path": "/api/orders/?page=200&page_size=25"},
]


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-dir", required=True)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    if not args.database_url:
        raise SystemExit("DATABASE_URL or --database-url is required")
    project_dir = str(Path(args.project_dir).resolve())
    sys.path.insert(0, project_dir)
    os.environ["DJANGO_SETTINGS_MODULE"] = "ledger.settings"
    os.environ["DATABASE_URL"] = args.database_url
    import django

    django.setup()
    from django.test import Client

    client = Client()
    requests = []
    for item in GOLDEN_REQUESTS:
        response = client.get(item["path"])
        if response.status_code != 200:
            raise SystemExit(
                f"{item['name']} returned {response.status_code}: {response.content[:200]!r}"
            )
        body = response.json()
        requests.append(
            {
                "name": item["name"],
                "method": "GET",
                "path": item["path"],
                "status": 200,
                "body_sha256": __import__("hashlib").sha256(
                    canonical(body).encode("utf-8")
                ).hexdigest(),
                "body": body,
            }
        )
        print(f"captured {item['name']} ({len(response.content)} bytes)")

    payload = {
        "policy_version": "order-recon-goldens-v1",
        "dataset": {
            "seed": 20260317,
            "customers": 8000,
            "orders": 50000,
            "order_items": 150000,
            "payments": 60000,
            "refunds": 12000,
        },
        "requests": requests,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"wrote {out_path} with {len(requests)} goldens")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())