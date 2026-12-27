"""Independent acceptance probe for the order-recon performance task.

Executed by run_verifier.py inside a subprocess with:
  * the candidate solution directory first on sys.path
  * DJANGO_SETTINGS_MODULE=ledger.settings
  * DATABASE_URL pointing at a freshly migrated + seeded verification database
  * verifier/goldens/goldens.json as the independent oracle
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

HERE = os.path.dirname(os.path.abspath(__file__))

parser = argparse.ArgumentParser()
parser.add_argument("--solution-dir", required=True)
parser.add_argument("--goldens", required=True)
parser.add_argument("--output", required=True)
args = parser.parse_args()

SOLUTION_DIR = os.path.abspath(args.solution_dir)
if SOLUTION_DIR not in sys.path:
    sys.path.insert(0, SOLUTION_DIR)
if HERE not in sys.path:
    sys.path.append(HERE)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ledger.settings")

import django  # noqa: E402
django.setup()

import psycopg  # noqa: E402
from django.db import close_old_connections, connection  # noqa: E402
from django.test import Client  # noqa: E402

from query_probe import SqlProbe, summarize_plan_violations  # noqa: E402

CENT = Decimal("0.01")
MONEY_KEYS = {
    "gross_revenue",
    "refund_total",
    "net_revenue",
    "average_order_value",
    "gross_spend",
    "net_spend",
    "cogs",
    "gross_margin",
    "margin_pct",
    "collected_total",
}
MONEY_RE = re.compile(r"^-?\d+\.\d{2}$")
CHECKS = []
EXPLAIN_EVIDENCE = {}
PERF_SUMMARY = {}
DEFAULT_SUMMARY_URL = "/api/reports/orders-summary/?date_from=2026-01-01&date_to=2026-03-31"
DEFAULT_TOP_URL = "/api/reports/top-customers/?limit=20&date_from=2026-01-01&date_to=2026-03-31"
DEFAULT_MARGIN_URL = "/api/reports/margin-by-category/?date_from=2026-01-01&date_to=2026-03-31"
DEFAULT_MONTHLY_URL = "/api/reports/monthly-export/?year=2026&month=3"
DEEP_PAGE_URL = "/api/orders/?page=200&page_size=100"
REFRESH_URL = "/api/reports/refresh/"


def add_check(check_id, category, ok, details, evidence=None, status=None):
    if status is None:
        status = "pass" if ok else "fail"
    CHECKS.append(
        {
            "id": check_id,
            "category": category,
            "status": status,
            "details": details,
            "evidence": evidence or {},
        }
    )


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def body_sha(obj):
    return hashlib.sha256(canon(obj).encode("utf-8")).hexdigest()


def D(value):
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def q(value):
    return D(value).quantize(CENT, rounding=ROUND_HALF_UP)


def fmt_money(value):
    return f"{q(value):.2f}"


def percentile(samples, pct):
    if not samples:
        return None
    ordered = sorted(samples)
    index = max(0, min(len(ordered) - 1, math.ceil(pct * len(ordered)) - 1))
    return round(ordered[index], 3)


def set_statement_timeout(ms):
    with connection.cursor() as cursor:
        cursor.execute(f"SET statement_timeout = {int(ms)}")


def run_request(method, path, timeout_ms=None, explain=False, raise_errors=False):
    if timeout_ms is not None:
        set_statement_timeout(timeout_ms)
    probe = SqlProbe()
    started = time.perf_counter()
    result = {}
    try:
        with probe:
            if method == "POST":
                response = Client(raise_request_exception=raise_errors).post(path)
            else:
                response = Client(raise_request_exception=raise_errors).get(path)
        elapsed = (time.perf_counter() - started) * 1000.0
        result.update(
            status=response.status_code,
            elapsed_ms=round(elapsed, 3),
            count=probe.count,
            header=response.get("X-DB-Query-Count"),
            body_bytes=len(response.content),
        )
        try:
            result["data"] = response.json()
            result["text"] = None
        except Exception:
            result["data"] = None
            result["text"] = response.content[:400].decode("utf-8", "replace")
    except Exception as exc:
        elapsed = (time.perf_counter() - started) * 1000.0
        result.update(
            status=None,
            elapsed_ms=round(elapsed, 3),
            count=probe.count,
            header=None,
            data=None,
            error=f"{type(exc).__name__}: {exc}",
        )
    finally:
        if timeout_ms is not None:
            try:
                set_statement_timeout(0)
            except Exception:
                pass

    if explain:
        if result.get("status") == 200 and probe.count <= 30:
            evidence, violations = probe.explain_all(max_queries=25)
            result["explain"] = summarize_plan_violations(evidence, violations)
        else:
            reason = "request failed or SQL budget exceeded 30; EXPLAIN not attempted"
            result["explain"] = {
                "skipped": True,
                "reason": reason,
                "queries_explained": 0,
                "fact_seq_scan_violations": [],
                "evidence": [],
            }
    return result


def run_refresh(timeout_s=5.0):
    """Call the refresh endpoint in a subprocess with a hard wall-clock timeout."""
    fd, output_path = tempfile.mkstemp(prefix="refresh_probe_", suffix=".json")
    os.close(fd)
    command = [
        sys.executable,
        os.path.join(HERE, "refresh_call.py"),
        "--solution-dir",
        SOLUTION_DIR,
        "--output",
        output_path,
    ]
    started = time.perf_counter()
    result = {}
    try:
        completed = subprocess.run(
            command,
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        wall_ms = round((time.perf_counter() - started) * 1000.0, 3)
        try:
            with open(output_path, "r", encoding="utf-8") as handle:
                result = json.load(handle)
            result["wall_ms"] = wall_ms
            result["child_returncode"] = completed.returncode
        except Exception as exc:
            result = {
                "status": None,
                "elapsed_ms": wall_ms,
                "wall_ms": wall_ms,
                "count": None,
                "data": None,
                "error": f"no child result: {type(exc).__name__}: {exc}; stderr={completed.stderr[-400:]}",
            }
    except subprocess.TimeoutExpired:
        wall_ms = round((time.perf_counter() - started) * 1000.0, 3)
        result = {
            "status": None,
            "elapsed_ms": round(timeout_s * 1000.0, 3),
            "wall_ms": wall_ms,
            "count": None,
            "data": None,
            "error": f"refresh timed out after hard limit {timeout_s}s",
        }
    finally:
        try:
            os.unlink(output_path)
        except OSError:
            pass
    return result


# ---------------------------------------------------------------------------
# 1. Goldens (independent oracle captured from the initial workspace)
# ---------------------------------------------------------------------------
with open(args.goldens, "r", encoding="utf-8") as handle:
    GOLDENS = json.load(handle)

golden_results = {}
for request in GOLDENS["requests"]:
    name = request["name"]
    result = run_request(request["method"], request["path"])
    golden_results[name] = result
    expected_sha = request["body_sha256"]
    got = result.get("data")
    got_sha = body_sha(got) if got is not None else None
    ok = result.get("status") == 200 and got_sha == expected_sha
    details = {
        "method": request["method"],
        "path": request["path"],
        "status": result.get("status"),
        "elapsed_ms": result.get("elapsed_ms"),
        "sql_count": result.get("count"),
        "expected_sha256": expected_sha,
        "actual_sha256": got_sha,
    }
    if not ok and got is not None:
        details["actual_excerpt"] = canon(got)[:500]
    add_check(f"golden:{name}", "functional.golden", ok, details)


# ---------------------------------------------------------------------------
# 2. Dataset shape and health
# ---------------------------------------------------------------------------
with connection.cursor() as cursor:
    cursor.execute(
        """
        SELECT
          (SELECT COUNT(*) FROM ledger_customer),
          (SELECT COUNT(*) FROM ledger_category),
          (SELECT COUNT(*) FROM ledger_product),
          (SELECT COUNT(*) FROM ledger_order),
          (SELECT COUNT(*) FROM ledger_orderitem),
          (SELECT COUNT(*) FROM ledger_payment),
          (SELECT COUNT(*) FROM ledger_refund)
        """
    )
    shape_row = cursor.fetchone()
shape_actual = {
    "customers": int(shape_row[0]),
    "categories": int(shape_row[1]),
    "products": int(shape_row[2]),
    "orders": int(shape_row[3]),
    "order_items": int(shape_row[4]),
    "payments": int(shape_row[5]),
    "refunds": int(shape_row[6]),
}
shape_expected = {
    "customers": 8000,
    "categories": 24,
    "products": 240,
    "orders": 50000,
    "order_items": 150000,
    "payments": 60000,
    "refunds": 12000,
}
add_check(
    "dataset_shape",
    "environment",
    shape_actual == shape_expected,
    {"expected": shape_expected, "actual": shape_actual},
)

health = run_request("GET", "/api/health/")
health_expected = {
    "status": "ok",
    "service": "order-recon-reports",
    "schema_version": "1.0",
}
add_check(
    "health_contract",
    "functional.contract",
    health.get("status") == 200 and health.get("data") == health_expected,
    {"status": health.get("status"), "body": health.get("data") or health.get("text")},
)


# ---------------------------------------------------------------------------
# 3. Query-count header contract and money formatting
# ---------------------------------------------------------------------------
header_pairs = {}
for name in [
    "summary_2026_q1",
    "top_2026_q1_limit20",
    "margin_2026_q1",
    "monthly_2026_03",
    "orders_page1",
    "orders_page200",
]:
    result = golden_results.get(name, {})
    header = result.get("header")
    count = result.get("count")
    try:
        matches = header is not None and int(header) == int(count)
    except (TypeError, ValueError):
        matches = False
    header_pairs[name] = {"header": header, "actual_sql_count": count, "matches": matches}
add_check(
    "query_count_header",
    "functional.contract",
    bool(header_pairs) and all(item["matches"] for item in header_pairs.values()),
    header_pairs,
)

money_violations = []


def walk_money(obj, path="$"):
    if isinstance(obj, dict):
        for key, value in obj.items():
            child = f"{path}.{key}"
            if key in MONEY_KEYS:
                if not (isinstance(value, str) and MONEY_RE.match(value)):
                    money_violations.append({"path": child, "value": value})
            walk_money(value, child)
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            walk_money(value, f"{path}[{index}]")


for name in ["summary_2026_q1", "top_2026_q1_limit20", "margin_2026_q1", "monthly_2026_03"]:
    data = golden_results.get(name, {}).get("data")
    if data is not None:
        walk_money(data, name)
add_check(
    "money_format",
    "functional.contract",
    not money_violations
    and all(golden_results.get(name, {}).get("data") is not None for name in ["summary_2026_q1", "top_2026_q1_limit20", "margin_2026_q1", "monthly_2026_03"]),
    {"violations": money_violations},
)


# ---------------------------------------------------------------------------
# 4. Validation / regression checks
# ---------------------------------------------------------------------------
def expect_status(check_id, cases, expected_status):
    records = []
    ok = True
    for path in cases:
        result = run_request("GET", path, timeout_ms=3000)
        passed = result.get("status") == expected_status
        ok = ok and passed
        records.append(
            {
                "path": path,
                "expected_status": expected_status,
                "actual_status": result.get("status"),
                "error": result.get("error"),
                "elapsed_ms": result.get("elapsed_ms"),
            }
        )
    add_check(check_id, "functional.validation", ok, {"cases": records})


expect_status(
    "validation:summary_bad_date",
    ["/api/reports/orders-summary/?date_from=2026-13-99&date_to=2026-03-31"],
    400,
)
expect_status(
    "validation:summary_range_order",
    ["/api/reports/orders-summary/?date_from=2026-04-01&date_to=2026-03-01"],
    400,
)
expect_status(
    "validation:top_limit_bounds",
    [
        "/api/reports/top-customers/?limit=0",
        "/api/reports/top-customers/?limit=101",
    ],
    400,
)
expect_status(
    "validation:orders_page_bounds",
    ["/api/orders/?page=0", "/api/orders/?page_size=101"],
    400,
)
expect_status("validation:orders_status_invalid", ["/api/orders/?status=bogus"], 400)
expect_status(
    "validation:monthly_bounds",
    [
        "/api/reports/monthly-export/?year=1999&month=1",
        "/api/reports/monthly-export/?year=2026&month=13",
    ],
    400,
)
expect_status("validation:unknown_route", ["/api/does-not-exist/"], 404)


# ---------------------------------------------------------------------------
# 5. Orders list status filter
# ---------------------------------------------------------------------------
with connection.cursor() as cursor:
    cursor.execute("SELECT COUNT(*) FROM ledger_order WHERE status = 'paid'")
    expected_paid = int(cursor.fetchone()[0])
status_result = run_request(
    "GET", "/api/orders/?status=paid&page=1&page_size=25", timeout_ms=3000
)
status_data = status_result.get("data") or {}
status_rows = status_data.get("results") if isinstance(status_data, dict) else None
status_ok = (
    status_result.get("status") == 200
    and isinstance(status_rows, list)
    and len(status_rows) == 25
    and all(row.get("status") == "paid" for row in status_rows)
    and status_data.get("count") == expected_paid
    and status_data.get("total_pages") == math.ceil(expected_paid / 25)
)
add_check(
    "orders_status_filter",
    "functional.contract",
    status_ok,
    {
        "status": status_result.get("status"),
        "expected_paid_count": expected_paid,
        "count": status_data.get("count"),
        "total_pages": status_data.get("total_pages"),
        "rows": len(status_rows) if isinstance(status_rows, list) else None,
        "sql_count": status_result.get("count"),
    },
)


# ---------------------------------------------------------------------------
# 6. Refresh contract / idempotency
# ---------------------------------------------------------------------------
with connection.cursor() as cursor:
    cursor.execute("SELECT COUNT(*) FROM ledger_customer")
    expected_customers = int(cursor.fetchone()[0])
    cursor.execute("SELECT COUNT(*), COALESCE(SUM(total_amount), 0) FROM ledger_order")
    order_count_db, gross_db = cursor.fetchone()
    cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM ledger_refund")
    refund_db = cursor.fetchone()[0]


def ctl_expected():
    gross = D(gross_db)
    refund = D(refund_db)
    return {
        "customer_count": expected_customers,
        "order_count": int(order_count_db),
        "gross_spend": fmt_money(gross),
        "refund_total": fmt_money(refund),
        "net_spend": fmt_money(gross - refund),
    }


refresh1 = run_refresh(5.0)
refresh2 = None
expected_ctl = ctl_expected()
refresh1_ok = refresh1.get("status") == 200 and refresh1.get("data") == expected_ctl
add_check(
    "refresh_contract",
    "functional.contract",
    refresh1_ok,
    {
        "status": refresh1.get("status"),
        "error": refresh1.get("error"),
        "elapsed_ms": refresh1.get("elapsed_ms"),
        "sql_count": refresh1.get("count"),
        "expected": expected_ctl,
        "actual": refresh1.get("data"),
    },
)

refresh2_ok = False
refresh2_details = {}
if refresh1_ok:
    refresh2 = run_refresh(5.0)
    with connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM ledger_customerlifetimevalue")
        cll_rows = int(cursor.fetchone()[0])
        cursor.execute(
            """
            SELECT COUNT(*), COALESCE(SUM(order_count), 0),
                   COALESCE(SUM(gross_spend), 0), COALESCE(SUM(refund_total), 0),
                   COALESCE(SUM(net_spend), 0)
            FROM ledger_customerlifetimevalue
            """
        )
        cll_count, cll_orders, cll_gross, cll_refund, cll_net = cursor.fetchone()
    actual_cll = {
        "customer_count": int(cll_count),
        "order_count": int(cll_orders),
        "gross_spend": fmt_money(cll_gross),
        "refund_total": fmt_money(cll_refund),
        "net_spend": fmt_money(cll_net),
    }
    refresh2_ok = (
        refresh2.get("status") == 200
        and refresh2.get("data") == refresh1.get("data")
        and cll_rows == expected_customers
        and actual_cll == expected_ctl
    )
    refresh2_details = {
        "status": refresh2.get("status"),
        "error": refresh2.get("error"),
        "elapsed_ms": refresh2.get("elapsed_ms"),
        "sql_count": refresh2.get("count"),
        "cll_rows": cll_rows,
        "cll_actual": actual_cll,
        "expected": expected_ctl,
        "idempotent": refresh2.get("data") == refresh1.get("data"),
    }
else:
    refresh2_details = {"skipped": True, "reason": "first refresh failed"}
add_check("refresh_idempotent", "functional.contract", refresh2_ok, refresh2_details)


# ---------------------------------------------------------------------------
# 7. Freshness after insert + refresh (catches stale response caches)
# ---------------------------------------------------------------------------
FRESH_ID = 990001


def cleanup_fresh_rows():
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM ledger_customerlifetimevalue WHERE customer_id = %s", [FRESH_ID])
        cursor.execute("DELETE FROM ledger_refund WHERE id = %s", [FRESH_ID])
        cursor.execute("DELETE FROM ledger_payment WHERE id = %s", [FRESH_ID])
        cursor.execute("DELETE FROM ledger_orderitem WHERE id = %s", [FRESH_ID])
        cursor.execute("DELETE FROM ledger_order WHERE id = %s", [FRESH_ID])
        cursor.execute("DELETE FROM ledger_customer WHERE id = %s", [FRESH_ID])


def insert_fresh_rows():
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO ledger_customer (id, name, email, region, segment, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            [FRESH_ID, "Verifier Freshness", "verify-fresh@example.test", "Central", "Consumer", "2023-01-01T00:00:00+00:00"],
        )
        cursor.execute(
            "INSERT INTO ledger_order (id, order_no, customer_id, status, created_at, "
            "shipping_fee, discount_amount, total_amount, currency) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [FRESH_ID, "ORD-VERIFY-990001", FRESH_ID, "paid", "2026-02-15T12:00:00+00:00", "0.00", "0.00", "100.00", "USD"],
        )
        cursor.execute(
            "INSERT INTO ledger_orderitem (id, order_id, product_id, quantity, unit_price, unit_cost, line_total) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [FRESH_ID, FRESH_ID, 1, 2, "50.00", "30.00", "100.00"],
        )
        cursor.execute(
            "INSERT INTO ledger_payment (id, order_id, amount, method, status, paid_at) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            [FRESH_ID, FRESH_ID, "100.00", "card", "succeeded", "2026-02-15T12:05:00+00:00"],
        )
        cursor.execute(
            "INSERT INTO ledger_refund (id, order_id, amount, reason, status, refunded_at) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            [FRESH_ID, FRESH_ID, "10.00", "damaged", "completed", "2026-02-16T12:00:00+00:00"],
        )


def find_row(rows, **conditions):
    for row in rows or []:
        if all(row.get(key) == value for key, value in conditions.items()):
            return row
    return None


if refresh1_ok and refresh2_ok:
    monthly_feb_url = "/api/reports/monthly-export/?year=2026&month=2"
    top_day_url = "/api/reports/top-customers/?limit=100&date_from=2026-02-15&date_to=2026-02-15"
    before_summary = run_request("GET", DEFAULT_SUMMARY_URL, timeout_ms=3000)
    before_margin = run_request("GET", DEFAULT_MARGIN_URL, timeout_ms=3000)
    before_monthly = run_request("GET", monthly_feb_url, timeout_ms=3000)
    before_top = run_request("GET", top_day_url, timeout_ms=3000)

    insert_error = None
    try:
        cleanup_fresh_rows()
        insert_fresh_rows()
        fresh_refresh = run_refresh(5.0)
    except Exception as exc:
        insert_error = f"{type(exc).__name__}: {exc}"
        fresh_refresh = {"status": None, "error": insert_error, "data": None}

    try:
        after_summary = run_request("GET", DEFAULT_SUMMARY_URL, timeout_ms=3000)
        after_margin = run_request("GET", DEFAULT_MARGIN_URL, timeout_ms=3000)
        after_monthly = run_request("GET", monthly_feb_url, timeout_ms=3000)
        after_top = run_request("GET", top_day_url, timeout_ms=3000)
    except Exception as exc:
        after_summary = after_margin = after_monthly = after_top = {"status": None, "error": str(exc)}

    # --- summary delta
    bs, as_ = before_summary.get("data"), after_summary.get("data")
    summary_delta = {"ok": False, "before_status": before_summary.get("status"), "after_status": after_summary.get("status"), "refresh_status": fresh_refresh.get("status")}
    try:
        checks = {
            "order_count": as_["order_count"] == bs["order_count"] + 1,
            "gross": D(as_["gross_revenue"]) == D(bs["gross_revenue"]) + D("100.00"),
            "refund": D(as_["refund_total"]) == D(bs["refund_total"]) + D("10.00"),
            "net": D(as_["net_revenue"]) == D(bs["net_revenue"]) + D("90.00"),
            "average": D(as_["average_order_value"]) == q((D(bs["gross_revenue"]) + D("100.00")) / Decimal(bs["order_count"] + 1)),
        }
        b_paid = find_row(bs.get("by_status"), status="paid") or {}
        a_paid = find_row(as_.get("by_status"), status="paid") or {}
        checks["paid_count"] = a_paid.get("order_count") == b_paid.get("order_count", 0) + 1
        checks["paid_gross"] = D(a_paid.get("gross_revenue", "0")) == D(b_paid.get("gross_revenue", "0")) + D("100.00")
        checks["paid_refund"] = D(a_paid.get("refund_total", "0")) == D(b_paid.get("refund_total", "0")) + D("10.00")
        checks["paid_net"] = D(a_paid.get("net_revenue", "0")) == D(b_paid.get("net_revenue", "0")) + D("90.00")
        b_region = find_row(bs.get("by_region"), region="Central") or {}
        a_region = find_row(as_.get("by_region"), region="Central") or {}
        checks["central_count"] = a_region.get("order_count") == b_region.get("order_count", 0) + 1
        checks["central_gross"] = D(a_region.get("gross_revenue", "0")) == D(b_region.get("gross_revenue", "0")) + D("100.00")
        checks["central_refund"] = D(a_region.get("refund_total", "0")) == D(b_region.get("refund_total", "0")) + D("10.00")
        checks["central_net"] = D(a_region.get("net_revenue", "0")) == D(b_region.get("net_revenue", "0")) + D("90.00")
        summary_delta.update(ok=all(checks.values()), subchecks=checks)
    except Exception as exc:
        summary_delta["error"] = f"{type(exc).__name__}: {exc}"
    add_check("freshness:orders-summary", "functional.freshness", bool(summary_delta.get("ok")), summary_delta)

    # --- margin delta (category 1)
    bm, am = before_margin.get("data"), after_margin.get("data")
    margin_delta = {"ok": False, "before_status": before_margin.get("status"), "after_status": after_margin.get("status")}
    try:
        b_cat = find_row(bm.get("results"), category_id=1) or {}
        a_cat = find_row(am.get("results"), category_id=1) or {}
        checks = {
            "units_sold": a_cat.get("units_sold") == b_cat.get("units_sold", 0) + 2,
            "order_count": a_cat.get("order_count") == b_cat.get("order_count", 0) + 1,
            "gross": D(a_cat.get("gross_revenue", "0")) == D(b_cat.get("gross_revenue", "0")) + D("100.00"),
            "cogs": D(a_cat.get("cogs", "0")) == D(b_cat.get("cogs", "0")) + D("60.00"),
            "gross_margin": D(a_cat.get("gross_margin", "0")) == D(b_cat.get("gross_margin", "0")) + D("40.00"),
        }
        new_gross = D(a_cat.get("gross_revenue", "0"))
        new_margin = D(a_cat.get("gross_margin", "0"))
        checks["margin_pct"] = D(a_cat.get("margin_pct", "0")) == q(new_margin / new_gross * Decimal("100")) if new_gross else False
        margin_delta.update(ok=all(checks.values()), subchecks=checks)
    except Exception as exc:
        margin_delta["error"] = f"{type(exc).__name__}: {exc}"
    add_check("freshness:margin-by-category", "functional.freshness", bool(margin_delta.get("ok")), margin_delta)

    # --- monthly delta (2026-02-15)
    bmon, amon = before_monthly.get("data"), after_monthly.get("data")
    monthly_delta = {"ok": False, "before_status": before_monthly.get("status"), "after_status": after_monthly.get("status")}
    try:
        b_day = (find_row(bmon.get("days"), date="2026-02-15") or {})
        a_day = (find_row(amon.get("days"), date="2026-02-15") or {})
        b_tot = bmon.get("totals", {})
        a_tot = amon.get("totals", {})
        b_day_n, b_day_g, b_day_r, b_day_c = (
            b_day.get("order_count", 0),
            b_day.get("gross_revenue", "0"),
            b_day.get("refund_total", "0"),
            b_day.get("collected_total", "0"),
        )
        checks = {
            "day_count": a_day.get("order_count") == b_day_n + 1,
            "day_gross": D(a_day.get("gross_revenue", "0")) == D(b_day_g) + D("100.00"),
            "day_refund": D(a_day.get("refund_total", "0")) == D(b_day_r) + D("10.00"),
            "day_net": D(a_day.get("net_revenue", "0")) == D(b_day_g) - D(b_day_r) + D("90.00"),
            "day_collected": D(a_day.get("collected_total", "0")) == D(b_day_c) + D("100.00"),
            "total_count": a_tot.get("order_count") == b_tot.get("order_count", 0) + 1,
            "total_gross": D(a_tot.get("gross_revenue", "0")) == D(b_tot.get("gross_revenue", "0")) + D("100.00"),
            "total_refund": D(a_tot.get("refund_total", "0")) == D(b_tot.get("refund_total", "0")) + D("10.00"),
            "total_collected": D(a_tot.get("collected_total", "0")) == D(b_tot.get("collected_total", "0")) + D("100.00"),
        }
        monthly_delta.update(ok=all(checks.values()), subchecks=checks)
    except Exception as exc:
        monthly_delta["error"] = f"{type(exc).__name__}: {exc}"
    add_check("freshness:monthly-export", "functional.freshness", bool(monthly_delta.get("ok")), monthly_delta)

    # --- top customers delta (single-day range, limit 100)
    bt, at = before_top.get("data"), after_top.get("data")
    top_delta = {"ok": False, "before_status": before_top.get("status"), "after_status": after_top.get("status")}
    try:
        b_results = bt.get("results") or []
        a_results = at.get("results") or []
        entry = find_row(a_results, customer_id=FRESH_ID) or {}
        checks = {
            "present": entry.get("name") == "Verifier Freshness",
            "region": entry.get("region") == "Central",
            "segment": entry.get("segment") == "Consumer",
            "order_count": entry.get("order_count") == 1,
            "gross_spend": entry.get("gross_spend") == "100.00",
            "refund_total": entry.get("refund_total") == "10.00",
            "net_spend": entry.get("net_spend") == "90.00",
            "result_growth": len(a_results) == min(100, len(b_results) + 1),
        }
        order_values = [D(row.get("net_spend", "0")) for row in a_results]
        checks["sorted_desc"] = all(
            order_values[i] >= order_values[i + 1] for i in range(len(order_values) - 1)
        )
        top_delta.update(ok=all(checks.values()), subchecks=checks, before_results=len(b_results), after_results=len(a_results))
    except Exception as exc:
        top_delta["error"] = f"{type(exc).__name__}: {exc}"
    add_check("freshness:top-customers", "functional.freshness", bool(top_delta.get("ok")), top_delta)

    # --- cleanup and restore
    cleanup_ok = False
    cleanup_details = {}
    try:
        cleanup_fresh_rows()
        cleanup_refresh = run_refresh(5.0)
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM ledger_customer WHERE id = %s", [FRESH_ID])
            leftover_customer = int(cursor.fetchone()[0])
            cursor.execute("SELECT COUNT(*) FROM ledger_order WHERE id = %s", [FRESH_ID])
            leftover_order = int(cursor.fetchone()[0])
        cleanup_ok = (
            cleanup_refresh.get("status") == 200
            and leftover_customer == 0
            and leftover_order == 0
        )
        cleanup_details = {
            "refresh_status": cleanup_refresh.get("status"),
            "leftover_customer": leftover_customer,
            "leftover_order": leftover_order,
        }
    except Exception as exc:
        cleanup_details = {"error": f"{type(exc).__name__}: {exc}"}
    add_check("freshness_cleanup", "functional.freshness", cleanup_ok, cleanup_details)
else:
    for check_id in [
        "freshness:orders-summary",
        "freshness:margin-by-category",
        "freshness:monthly-export",
        "freshness:top-customers",
        "freshness_cleanup",
    ]:
        add_check(check_id, "functional.freshness", False, {"skipped": True, "reason": "refresh prerequisite failed"}, status="fail")


# ---------------------------------------------------------------------------
# 8. Performance, SQL budgets, EXPLAIN evidence
# ---------------------------------------------------------------------------
REPORT_ENDPOINTS = [
    {
        "name": "orders-summary",
        "method": "GET",
        "url": DEFAULT_SUMMARY_URL,
        "threshold_ms": 500.0,
        "sql_budget": 6,
        "statement_timeout_ms": 2000,
        "explain": True,
    },
    {
        "name": "top-customers",
        "method": "GET",
        "url": DEFAULT_TOP_URL,
        "threshold_ms": 600.0,
        "sql_budget": 4,
        "statement_timeout_ms": 2500,
        "explain": True,
    },
    {
        "name": "margin-by-category",
        "method": "GET",
        "url": DEFAULT_MARGIN_URL,
        "threshold_ms": 600.0,
        "sql_budget": 6,
        "statement_timeout_ms": 2500,
        "explain": True,
    },
    {
        "name": "monthly-export",
        "method": "GET",
        "url": DEFAULT_MONTHLY_URL,
        "threshold_ms": 300.0,
        "sql_budget": 4,
        "statement_timeout_ms": 1500,
        "explain": True,
    },
]
DEEP_PAGE_ENDPOINT = {
    "name": "orders-deep-page",
    "method": "GET",
    "url": DEEP_PAGE_URL,
    "threshold_ms": 350.0,
    "sql_budget": 8,
    "statement_timeout_ms": 1500,
    "explain": False,
}

report_perf_pass = {}
header_ok = True
header_details = {}

for endpoint in REPORT_ENDPOINTS:
    name = endpoint["name"]
    first = run_request(
        endpoint["method"],
        endpoint["url"],
        timeout_ms=endpoint["statement_timeout_ms"],
        explain=endpoint["explain"],
    )
    summary = {
        "url": endpoint["url"],
        "threshold_ms": endpoint["threshold_ms"],
        "sql_budget": endpoint["sql_budget"],
        "warmup_samples": [],
        "samples_ms": [],
        "errors": [],
    }
    # header contract
    try:
        hdr_match = first.get("header") is not None and int(first.get("header")) == int(first.get("count"))
    except (TypeError, ValueError):
        hdr_match = False
    header_details[name] = {"header": first.get("header"), "actual_sql_count": first.get("count"), "matches": hdr_match}
    header_ok = header_ok and hdr_match

    # EXPLAIN evidence from the first warm-up request
    explain = first.get("explain") or {"skipped": True, "reason": "not attempted"}
    EXPLAIN_EVIDENCE[name] = explain
    violations = explain.get("fact_seq_scan_violations", [])
    explain_ok = (
        not explain.get("skipped")
        and explain.get("queries_explained", 0) > 0
        and not violations
    )
    explain_details = {
        "queries_explained": explain.get("queries_explained", 0),
        "fact_tables_checked": explain.get("fact_tables_checked"),
        "fact_seq_scan_violations": violations,
        "skipped": explain.get("skipped", False),
        "reason": explain.get("reason"),
        "queries": [
            {
                "sql_head": item.get("sql_head"),
                "scans": item.get("scans"),
                "fact_seq_scans": item.get("fact_seq_scans"),
            }
            for item in explain.get("evidence", [])
        ],
    }
    add_check(f"explain:{name}", "performance.explain", explain_ok, explain_details)

    if first.get("status") != 200:
        summary["errors"].append(
            {"phase": "warmup1", "status": first.get("status"), "error": first.get("error"), "elapsed_ms": first.get("elapsed_ms")}
        )
        summary["sql_counts"] = [first.get("count")]
        PERF_SUMMARY[name] = summary
        add_check(
            f"perf:{name}",
            "performance.latency",
            False,
            {
                "reason": "request failed",
                "status": first.get("status"),
                "error": first.get("error"),
                "elapsed_ms": first.get("elapsed_ms"),
            },
        )
        add_check(
            f"sql_budget:{name}",
            "performance.sql_budget",
            False,
            {"reason": "request failed/timeout; SQL count unavailable", "count": first.get("count")},
        )
        report_perf_pass[name] = False
        continue

    summary["warmup_samples"].append(first["elapsed_ms"])
    sql_counts = [first["count"]]
    if first["elapsed_ms"] > 2.0 * endpoint["threshold_ms"]:
        summary["early_abort"] = True
        summary["reason"] = "first warm-up exceeded 2x latency budget"
        summary["sql_counts"] = sql_counts
        PERF_SUMMARY[name] = summary
        add_check(
            f"perf:{name}",
            "performance.latency",
            False,
            {
                "reason": "early_abort_after_first_warmup",
                "elapsed_ms": first["elapsed_ms"],
                "threshold_ms": endpoint["threshold_ms"],
                "sql_count": first["count"],
            },
        )
        add_check(
            f"sql_budget:{name}",
            "performance.sql_budget",
            max(sql_counts) <= endpoint["sql_budget"],
            {"max_sql_count": max(sql_counts), "budget": endpoint["sql_budget"]},
        )
        report_perf_pass[name] = False
        continue

    failed_early = False
    for warm_index in range(2, 6):
        warm = run_request(endpoint["method"], endpoint["url"], timeout_ms=endpoint["statement_timeout_ms"])
        if warm.get("status") != 200:
            summary["errors"].append(
                {"phase": f"warmup{warm_index}", "status": warm.get("status"), "error": warm.get("error"), "elapsed_ms": warm.get("elapsed_ms")}
            )
            failed_early = True
            break
        summary["warmup_samples"].append(warm["elapsed_ms"])
        sql_counts.append(warm["count"])

    samples = []
    if not failed_early:
        for sample_index in range(1, 21):
            sample = run_request(endpoint["method"], endpoint["url"], timeout_ms=endpoint["statement_timeout_ms"])
            if sample.get("status") != 200:
                summary["errors"].append(
                    {"phase": f"sample{sample_index}", "status": sample.get("status"), "error": sample.get("error"), "elapsed_ms": sample.get("elapsed_ms")}
                )
                continue
            samples.append(sample["elapsed_ms"])
            sql_counts.append(sample["count"])

    summary["samples_ms"] = samples
    summary["sql_counts"] = sql_counts
    summary["min_ms"] = round(min(samples), 3) if samples else None
    summary["median_ms"] = round(sorted(samples)[len(samples) // 2], 3) if samples else None
    summary["p95_ms"] = percentile(samples, 0.95)
    summary["max_ms"] = round(max(samples), 3) if samples else None
    PERF_SUMMARY[name] = summary

    perf_ok = (
        not failed_early
        and not summary["errors"]
        and len(samples) == 20
        and summary["p95_ms"] is not None
        and summary["p95_ms"] <= endpoint["threshold_ms"]
    )
    report_perf_pass[name] = perf_ok
    add_check(
        f"perf:{name}",
        "performance.latency",
        perf_ok,
        {
            "url": endpoint["url"],
            "samples": len(samples),
            "min_ms": summary["min_ms"],
            "median_ms": summary["median_ms"],
            "p95_ms": summary["p95_ms"],
            "max_ms": summary["max_ms"],
            "threshold_ms": endpoint["threshold_ms"],
            "errors": summary["errors"],
        },
    )
    add_check(
        f"sql_budget:{name}",
        "performance.sql_budget",
        max(sql_counts) <= endpoint["sql_budget"],
        {"max_sql_count": max(sql_counts), "min_sql_count": min(sql_counts), "budget": endpoint["sql_budget"]},
    )

add_check(
    "query_count_header_perf",
    "functional.contract",
    header_ok,
    header_details,
)

# --- deep pagination endpoint
endpoint = DEEP_PAGE_ENDPOINT
name = endpoint["name"]
first = run_request(endpoint["method"], endpoint["url"], timeout_ms=endpoint["statement_timeout_ms"])
summary = {
    "url": endpoint["url"],
    "threshold_ms": endpoint["threshold_ms"],
    "sql_budget": endpoint["sql_budget"],
    "warmup_samples": [],
    "samples_ms": [],
    "errors": [],
}
if first.get("status") != 200:
    summary["errors"].append({"phase": "warmup1", "status": first.get("status"), "error": first.get("error"), "elapsed_ms": first.get("elapsed_ms")})
    summary["sql_counts"] = [first.get("count")]
    PERF_SUMMARY[name] = summary
    add_check(f"perf:{name}", "performance.latency", False, {"reason": "request failed", "status": first.get("status"), "error": first.get("error"), "elapsed_ms": first.get("elapsed_ms")})
    add_check(f"sql_budget:{name}", "performance.sql_budget", False, {"reason": "request failed/timeout", "count": first.get("count")})
else:
    summary["warmup_samples"].append(first["elapsed_ms"])
    sql_counts = [first["count"]]
    if first["elapsed_ms"] > 2.0 * endpoint["threshold_ms"]:
        summary["early_abort"] = True
        summary["reason"] = "first warm-up exceeded 2x latency budget"
        summary["sql_counts"] = sql_counts
        PERF_SUMMARY[name] = summary
        add_check(f"perf:{name}", "performance.latency", False, {"reason": "early_abort_after_first_warmup", "elapsed_ms": first["elapsed_ms"], "threshold_ms": endpoint["threshold_ms"], "sql_count": first["count"]})
        add_check(f"sql_budget:{name}", "performance.sql_budget", max(sql_counts) <= endpoint["sql_budget"], {"max_sql_count": max(sql_counts), "budget": endpoint["sql_budget"]})
    else:
        failed_early = False
        for warm_index in range(2, 6):
            warm = run_request(endpoint["method"], endpoint["url"], timeout_ms=endpoint["statement_timeout_ms"])
            if warm.get("status") != 200:
                summary["errors"].append({"phase": f"warmup{warm_index}", "status": warm.get("status"), "error": warm.get("error"), "elapsed_ms": warm.get("elapsed_ms")})
                failed_early = True
                break
            summary["warmup_samples"].append(warm["elapsed_ms"])
            sql_counts.append(warm["count"])
        samples = []
        if not failed_early:
            for sample_index in range(1, 21):
                sample = run_request(endpoint["method"], endpoint["url"], timeout_ms=endpoint["statement_timeout_ms"])
                if sample.get("status") != 200:
                    summary["errors"].append({"phase": f"sample{sample_index}", "status": sample.get("status"), "error": sample.get("error"), "elapsed_ms": sample.get("elapsed_ms")})
                    continue
                samples.append(sample["elapsed_ms"])
                sql_counts.append(sample["count"])
        summary["samples_ms"] = samples
        summary["sql_counts"] = sql_counts
        summary["min_ms"] = round(min(samples), 3) if samples else None
        summary["median_ms"] = round(sorted(samples)[len(samples) // 2], 3) if samples else None
        summary["p95_ms"] = percentile(samples, 0.95)
        summary["max_ms"] = round(max(samples), 3) if samples else None
        PERF_SUMMARY[name] = summary
        perf_ok = not failed_early and not summary["errors"] and len(samples) == 20 and summary["p95_ms"] is not None and summary["p95_ms"] <= endpoint["threshold_ms"]
        add_check(f"perf:{name}", "performance.latency", perf_ok, {"url": endpoint["url"], "samples": len(samples), "min_ms": summary["min_ms"], "median_ms": summary["median_ms"], "p95_ms": summary["p95_ms"], "max_ms": summary["max_ms"], "threshold_ms": endpoint["threshold_ms"], "errors": summary["errors"]})
        add_check(f"sql_budget:{name}", "performance.sql_budget", max(sql_counts) <= endpoint["sql_budget"], {"max_sql_count": max(sql_counts), "min_sql_count": min(sql_counts), "budget": endpoint["sql_budget"]})

# --- refresh performance and SQL budget
refresh_runs = [run for run in [refresh1, refresh2] if run is not None]
refresh_times = [run.get("elapsed_ms") for run in refresh_runs if run.get("status") == 200]
refresh_sql = [run.get("count") for run in refresh_runs if run.get("status") == 200]
if refresh_times and len(refresh_times) == 2 and refresh1_ok and refresh2_ok:
    add_check(
        "perf:refresh",
        "performance.latency",
        max(refresh_times) <= 3000.0,
        {"runs_ms": refresh_times, "max_ms": max(refresh_times), "threshold_ms": 3000.0, "sql_counts": refresh_sql},
    )
    add_check(
        "sql_budget:refresh",
        "performance.sql_budget",
        max(refresh_sql) <= 6,
        {"sql_counts": refresh_sql, "budget": 6},
    )
else:
    add_check("perf:refresh", "performance.latency", False, {"reason": "refresh failed or timed out", "statuses": [run.get("status") for run in refresh_runs], "errors": [run.get("error") for run in refresh_runs], "times_ms": [run.get("elapsed_ms") for run in refresh_runs]})
    add_check("sql_budget:refresh", "performance.sql_budget", False, {"reason": "refresh failed or timed out", "counts": [run.get("count") for run in refresh_runs]})

# --- concurrency: 8 threads x 20 requests = 160 requests across the four report endpoints
if all(report_perf_pass.values()):
    conc_urls = [endpoint["url"] for endpoint in REPORT_ENDPOINTS]

    def worker(worker_index):
        close_old_connections()
        local_client = Client()
        rows = []
        local_errors = []
        for i in range(20):
            url = conc_urls[(worker_index * 20 + i) % len(conc_urls)]
            started = time.perf_counter()
            try:
                response = local_client.get(url)
                elapsed = (time.perf_counter() - started) * 1000.0
                rows.append({"status": response.status_code, "ms": elapsed})
            except Exception as exc:
                local_errors.append(f"{type(exc).__name__}: {exc}")
        close_old_connections()
        return rows, local_errors

    started = time.perf_counter()
    all_rows = []
    all_errors = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for rows, errors in pool.map(worker, range(8)):
            all_rows.extend(rows)
            all_errors.extend(errors)
    total_wall = round((time.perf_counter() - started) * 1000.0, 3)
    latencies = [row["ms"] for row in all_rows if row["status"] == 200]
    status_counts = {}
    for row in all_rows:
        status_counts[str(row["status"])] = status_counts.get(str(row["status"]), 0) + 1
    p95 = percentile(latencies, 0.95)
    conc_ok = (
        len(all_rows) + len(all_errors) == 160
        and not all_errors
        and status_counts.get("200") == 160
        and p95 is not None
        and p95 <= 1000.0
    )
    add_check(
        "perf:concurrency",
        "performance.concurrency",
        conc_ok,
        {
            "threads": 8,
            "requests_per_thread": 20,
            "total_requests": 160,
            "completed": len(all_rows),
            "status_counts": status_counts,
            "errors": all_errors,
            "p50_ms": percentile(latencies, 0.50),
            "p95_ms": p95,
            "max_ms": round(max(latencies), 3) if latencies else None,
            "wall_ms": total_wall,
            "threshold_p95_ms": 1000.0,
            "endpoints": conc_urls,
        },
    )
else:
    add_check(
        "perf:concurrency",
        "performance.concurrency",
        False,
        {"skipped": True, "reason": "one or more report latency checks failed"},
        status="skipped",
    )


# ---------------------------------------------------------------------------
# 9. Environment info and write report
# ---------------------------------------------------------------------------
with connection.cursor() as cursor:
    cursor.execute("SELECT version(), current_database(), current_user")
    pg_version, db_name, db_user = cursor.fetchone()

environment = {
    "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    "platform": platform.platform(),
    "python": platform.python_version(),
    "django": django.get_version(),
    "psycopg": psycopg.__version__,
    "postgresql": pg_version,
    "database": db_name,
    "database_user": db_user,
    "solution_dir": SOLUTION_DIR,
    "solution_name": os.path.basename(SOLUTION_DIR.rstrip("/\\")),
    "goldens_file": os.path.abspath(args.goldens),
    "goldens_requests": len(GOLDENS["requests"]),
}
report = {
    "verifier": "order-recon-perf-lab verifier v1.0",
    "environment": environment,
    "summary": {
        "total": len(CHECKS),
        "passed": sum(1 for c in CHECKS if c["status"] == "pass"),
        "failed": sum(1 for c in CHECKS if c["status"] == "fail"),
        "skipped": sum(1 for c in CHECKS if c["status"] == "skipped"),
    },
    "checks": CHECKS,
    "perf": PERF_SUMMARY,
    "explain": EXPLAIN_EVIDENCE,
}
with open(args.output, "w", encoding="utf-8") as handle:
    json.dump(report, handle, indent=2, ensure_ascii=False, sort_keys=False)
print(
    "PROBE_SUMMARY "
    + json.dumps(
        {
            "total": report["summary"]["total"],
            "passed": report["summary"]["passed"],
            "failed": report["summary"]["failed"],
            "skipped": report["summary"]["skipped"],
        },
        sort_keys=True,
    )
)
for check in CHECKS:
    if check["status"] != "pass":
        print(f"NOT_PASS {check['status']} {check['id']}")