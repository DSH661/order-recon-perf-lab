"""Independent SQL counting and EXPLAIN evidence helpers for the verifier.

Only standard Django/psycopg APIs are used.  The probe never relies on
Django's DEBUG query log (which truncates at 9000 entries).
"""
from __future__ import annotations

from contextlib import ContextDecorator

from django.db import connection

FACT_TABLES = {
    "ledger_order",
    "ledger_orderitem",
    "ledger_payment",
    "ledger_refund",
}
DIMENSION_TABLES = {"ledger_customer", "ledger_category", "ledger_product"}


class SqlProbe(ContextDecorator):
    """Records every SQL statement executed inside the with-block."""

    def __init__(self):
        self.calls = []
        self._enabled = True
        self._wrapper = None

    def _wrap(self, execute, sql, params, many, context):
        if self._enabled:
            frozen = params
            if isinstance(params, list):
                frozen = tuple(params)
            elif isinstance(params, dict):
                frozen = dict(params)
            self.calls.append((sql, frozen, bool(many)))
        return execute(sql, params, many, context)

    def __enter__(self):
        self._wrapper = connection.execute_wrapper(self._wrap)
        self._wrapper.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._wrapper is not None:
            return self._wrapper.__exit__(exc_type, exc, tb)
        return False

    @property
    def count(self):
        return len(self.calls)

    def explain_all(self, max_queries=25):
        """Run EXPLAIN on captured read queries and return evidence + violations."""
        evidence = []
        fact_violations = []
        self._enabled = False
        try:
            for index, (sql, params, many) in enumerate(self.calls[:max_queries]):
                stripped = sql.lstrip()
                if many or not (stripped.upper().startswith("SELECT") or stripped.upper().startswith("WITH")):
                    continue
                record = {"index": index, "sql_head": " ".join(stripped.split())[:180]}
                try:
                    with connection.cursor() as cursor:
                        cursor.execute("EXPLAIN (FORMAT JSON) " + sql, params)
                        raw = cursor.fetchone()[0]
                    root = raw[0] if isinstance(raw, list) else raw
                    if isinstance(root, dict) and "Plan" in root:
                        root = root["Plan"]
                    nodes = list(_walk(root))
                    seq_relations = sorted(
                        {
                            str(node.get("Relation Name"))
                            for node in nodes
                            if node.get("Node Type") == "Seq Scan"
                        }
                    )
                    scans = sorted(
                        {
                            f"{node.get('Node Type')}:{node.get('Relation Name') or node.get('Index Name') or '?'}"
                            for node in nodes
                            if "Scan" in str(node.get("Node Type", ""))
                        }
                    )
                    fact_seq = sorted(set(seq_relations) & FACT_TABLES)
                    record["seq_scan_relations"] = seq_relations
                    record["fact_seq_scans"] = fact_seq
                    record["scans"] = scans
                    if fact_seq:
                        fact_violations.append({"index": index, "relations": fact_seq, "sql_head": record["sql_head"]})
                except Exception as exc:  # pragma: no cover - diagnostic path
                    record["explain_error"] = f"{type(exc).__name__}: {exc}"
                evidence.append(record)
        finally:
            self._enabled = True
        return evidence, fact_violations


def _walk(node):
    if not isinstance(node, dict):
        return
    yield node
    for child in node.get("Plans", []) or []:
        yield from _walk(child)


def summarize_plan_violations(evidence, violations):
    return {
        "queries_explained": len(evidence),
        "fact_tables_checked": sorted(FACT_TABLES),
        "fact_seq_scan_violations": violations,
        "evidence": evidence,
    }