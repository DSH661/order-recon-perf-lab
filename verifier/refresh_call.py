"""Run POST /api/reports/refresh/ in a short-lived subprocess.

The parent verifier enforces a hard wall-clock timeout so a pathologically slow
refresh implementation cannot hang the whole verification run.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))

parser = argparse.ArgumentParser()
parser.add_argument("--solution-dir", required=True)
parser.add_argument("--output", required=True)
args = parser.parse_args()

SOLUTION_DIR = os.path.abspath(args.solution_dir)
if SOLUTION_DIR not in sys.path:
    sys.path.insert(0, SOLUTION_DIR)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ledger.settings")

import django  # noqa: E402
django.setup()

from django.db import connection  # noqa: E402
from django.test import Client  # noqa: E402

counter = [0]


def wrapper(execute, sql, params, many, context):
    counter[0] += 1
    return execute(sql, params, many, context)


started = time.perf_counter()
result = {"status": None, "elapsed_ms": None, "count": counter[0], "header": None, "data": None, "error": None}
try:
    with connection.execute_wrapper(wrapper):
        response = Client(raise_request_exception=False).post("/api/reports/refresh/")
    result["elapsed_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
    result["status"] = response.status_code
    result["count"] = counter[0]
    result["header"] = response.get("X-DB-Query-Count")
    try:
        result["data"] = response.json()
    except Exception:
        result["data"] = None
        result["text"] = response.content[:400].decode("utf-8", "replace")
except Exception as exc:
    result["elapsed_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
    result["count"] = counter[0]
    result["error"] = f"{type(exc).__name__}: {exc}"

with open(args.output, "w", encoding="utf-8") as handle:
    json.dump(result, handle, ensure_ascii=False)