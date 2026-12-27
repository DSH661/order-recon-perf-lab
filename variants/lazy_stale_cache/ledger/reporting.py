from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from decimal import Decimal, ROUND_HALF_UP

from django.db import connection
from django.db.models import (
    Count,
    DecimalField,
    ExpressionWrapper,
    F,
    OuterRef,
    Subquery,
    Sum,
    Value,
)
from django.db.models.functions import Coalesce, TruncDate
from rest_framework.exceptions import ValidationError

from .models import Category, CustomerLifetimeValue, Order, OrderItem, Payment, Refund

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
MONEY_FIELD = DecimalField(max_digits=20, decimal_places=2)
DEFAULT_DATE_FROM = date(2026, 1, 1)
DEFAULT_DATE_TO = date(2026, 3, 31)


def _refund_per_order():
    return Coalesce(
        Subquery(
            Refund.objects.filter(order_id=OuterRef("pk"))
            .values("order_id")
            .annotate(total=Sum("amount"))
            .values("total")[:1],
            output_field=MONEY_FIELD,
        ),
        Value(ZERO, output_field=MONEY_FIELD),
        output_field=MONEY_FIELD,
    )


def _payments_per_order():
    return Coalesce(
        Subquery(
            Payment.objects.filter(order_id=OuterRef("pk"))
            .values("order_id")
            .annotate(total=Sum("amount"))
            .values("total")[:1],
            output_field=MONEY_FIELD,
        ),
        Value(ZERO, output_field=MONEY_FIELD),
        output_field=MONEY_FIELD,
    )


def money(value) -> str:
    if value is None:
        value = ZERO
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    return f"{value.quantize(CENT, rounding=ROUND_HALF_UP):.2f}"


def _parse_date(value: str | None, default: date, field: str) -> date:
    if value in (None, ""):
        return default
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValidationError({"detail": f"{field} must be YYYY-MM-DD"}) from exc


def parse_date_range(params) -> tuple[str, str, datetime, datetime]:
    start_date = _parse_date(params.get("date_from"), DEFAULT_DATE_FROM, "date_from")
    end_date = _parse_date(params.get("date_to"), DEFAULT_DATE_TO, "date_to")
    if start_date > end_date:
        raise ValidationError({"detail": "date_from must be <= date_to"})
    start_dt = datetime.combine(start_date, time.min, tzinfo=dt_timezone.utc)
    end_dt = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=dt_timezone.utc)
    return start_date.isoformat(), end_date.isoformat(), start_dt, end_dt


def parse_month(params) -> tuple[int, int, datetime, datetime]:
    year_raw = params.get("year", "2026")
    month_raw = params.get("month", "3")
    try:
        year = int(year_raw)
        month = int(month_raw)
    except (TypeError, ValueError) as exc:
        raise ValidationError({"detail": "year and month must be integers"}) from exc
    if year < 2000 or year > 2100 or month < 1 or month > 12:
        raise ValidationError({"detail": "year must be 2000..2100 and month 1..12"})
    start_dt = datetime(year, month, 1, tzinfo=dt_timezone.utc)
    if month == 12:
        end_dt = datetime(year + 1, 1, 1, tzinfo=dt_timezone.utc)
    else:
        end_dt = datetime(year, month + 1, 1, tzinfo=dt_timezone.utc)
    return year, month, start_dt, end_dt


def parse_limit(params, default: int = 20, maximum: int = 100) -> int:
    raw = params.get("limit", str(default))
    try:
        limit = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValidationError({"detail": "limit must be an integer"}) from exc
    if limit < 1 or limit > maximum:
        raise ValidationError({"detail": f"limit must be 1..{maximum}"})
    return limit


def parse_page(params) -> tuple[int, int]:
    try:
        page = int(params.get("page", "1"))
        page_size = int(params.get("page_size", "25"))
    except (TypeError, ValueError) as exc:
        raise ValidationError({"detail": "page and page_size must be integers"}) from exc
    if page < 1 or page_size < 1 or page_size > 100:
        raise ValidationError({"detail": "page must be >= 1 and page_size must be 1..100"})
    return page, page_size


def orders_summary_payload(params) -> dict:
    date_from, date_to, start_dt, end_dt = parse_date_range(params)
    orders = Order.objects.filter(
        created_at__gte=start_dt, created_at__lt=end_dt
    ).annotate(refund_amount=_refund_per_order())

    totals = orders.aggregate(
        order_count=Count("id"), gross=Sum("total_amount"), refund=Sum("refund_amount")
    )
    order_count = int(totals["order_count"] or 0)
    gross = totals["gross"] or ZERO
    refund_total = totals["refund"] or ZERO

    status_orders = orders.values("status").annotate(
        order_count=Count("id"),
        gross=Sum("total_amount"),
        refund=Sum("refund_amount"),
    )
    region_orders = orders.values("customer__region").annotate(
        order_count=Count("id"),
        gross=Sum("total_amount"),
        refund=Sum("refund_amount"),
    )

    by_status = []
    for row in sorted(status_orders, key=lambda r: r["status"]):
        status = row["status"]
        status_gross = row["gross"] or ZERO
        status_refund = row["refund"] or ZERO
        by_status.append(
            {
                "status": status,
                "order_count": int(row["order_count"]),
                "gross_revenue": money(status_gross),
                "refund_total": money(status_refund),
                "net_revenue": money(status_gross - status_refund),
            }
        )

    by_region = []
    for row in sorted(region_orders, key=lambda r: r["customer__region"]):
        region = row["customer__region"]
        region_gross = row["gross"] or ZERO
        region_refund = row["refund"] or ZERO
        by_region.append(
            {
                "region": region,
                "order_count": int(row["order_count"]),
                "gross_revenue": money(region_gross),
                "refund_total": money(region_refund),
                "net_revenue": money(region_gross - region_refund),
            }
        )

    average = (gross / Decimal(order_count)) if order_count else ZERO
    return {
        "date_from": date_from,
        "date_to": date_to,
        "order_count": order_count,
        "gross_revenue": money(gross),
        "refund_total": money(refund_total),
        "net_revenue": money(gross - refund_total),
        "average_order_value": money(average),
        "by_status": by_status,
        "by_region": by_region,
    }


def top_customers_payload(params) -> dict:
    date_from, date_to, start_dt, end_dt = parse_date_range(params)
    limit = parse_limit(params, default=20, maximum=100)

    order_rows = (
        Order.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt)
        .annotate(refund_amount=_refund_per_order())
        .values(
            "customer_id",
            "customer__name",
            "customer__region",
            "customer__segment",
        )
        .annotate(
            order_count=Count("id"),
            gross=Sum("total_amount"),
            refund=Sum("refund_amount"),
        )
    )

    rows = []
    for row in order_rows:
        gross = row["gross"] or ZERO
        refund = row["refund"] or ZERO
        rows.append(
            {
                "customer_id": row["customer_id"],
                "name": row["customer__name"],
                "region": row["customer__region"],
                "segment": row["customer__segment"],
                "order_count": int(row["order_count"]),
                "gross": gross,
                "refund": refund,
                "net": gross - refund,
            }
        )
    rows.sort(key=lambda row: (-row["net"], row["customer_id"]))
    rows = rows[:limit]

    results = []
    for rank, row in enumerate(rows, start=1):
        results.append(
            {
                "rank": rank,
                "customer_id": row["customer_id"],
                "name": row["name"],
                "region": row["region"],
                "segment": row["segment"],
                "order_count": row["order_count"],
                "gross_spend": money(row["gross"]),
                "refund_total": money(row["refund"]),
                "net_spend": money(row["net"]),
            }
        )
    return {
        "date_from": date_from,
        "date_to": date_to,
        "limit": limit,
        "results": results,
    }


def margin_by_category_payload(params) -> dict:
    date_from, date_to, start_dt, end_dt = parse_date_range(params)
    categories = list(Category.objects.order_by("id").values("id", "name"))
    order_ids = list(
        Order.objects.filter(
            created_at__gte=start_dt, created_at__lt=end_dt
        ).values_list("id", flat=True)
    )
    cogs_expr = ExpressionWrapper(
        F("quantity") * F("unit_cost"),
        output_field=DecimalField(max_digits=20, decimal_places=2),
    )
    agg_rows = (
        OrderItem.objects.filter(order_id__in=order_ids)
        .values("product__category_id")
        .annotate(
            units_sold=Sum("quantity"),
            order_count=Count("order_id", distinct=True),
            gross=Sum("line_total"),
            cogs=Sum(cogs_expr),
        )
        if order_ids
        else []
    )
    by_category = {row["product__category_id"]: row for row in agg_rows}
    rows = []
    for category in categories:
        row = by_category.get(category["id"], {})
        gross = row.get("gross") or ZERO
        cogs = row.get("cogs") or ZERO
        gross_margin = gross - cogs
        margin_pct = (gross_margin / gross * Decimal("100")) if gross else ZERO
        rows.append(
            {
                "category_id": category["id"],
                "category": category["name"],
                "units_sold": int(row.get("units_sold") or 0),
                "order_count": int(row.get("order_count") or 0),
                "gross_revenue": money(gross),
                "cogs": money(cogs),
                "gross_margin": money(gross_margin),
                "margin_pct": money(margin_pct),
                "sort_margin": gross_margin,
            }
        )
    rows.sort(key=lambda row: (-row["sort_margin"], row["category_id"]))
    for row in rows:
        row.pop("sort_margin")
    return {
        "date_from": date_from,
        "date_to": date_to,
        "results": rows,
    }


def monthly_export_payload(params) -> dict:
    year, month, start_dt, end_dt = parse_month(params)

    day_rows = (
        Order.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt)
        .annotate(
            refund_amount=_refund_per_order(),
            collected_amount=_payments_per_order(),
            day=TruncDate("created_at", tzinfo=dt_timezone.utc),
        )
        .values("day")
        .annotate(
            order_count=Count("id"),
            gross=Sum("total_amount"),
            refund=Sum("refund_amount"),
            collected=Sum("collected_amount"),
        )
    )

    orders_by_day = {row["day"]: row for row in day_rows}
    days = []
    totals_count = 0
    totals_gross = ZERO
    totals_refund = ZERO
    totals_collected = ZERO
    cursor_day = start_dt.date()
    last_day = end_dt.date()
    while cursor_day < last_day:
        row = orders_by_day.get(cursor_day, {})
        count = int(row.get("order_count") or 0)
        gross = row.get("gross") or ZERO
        refund = row.get("refund") or ZERO
        collected = row.get("collected") or ZERO
        days.append(
            {
                "date": cursor_day.isoformat(),
                "order_count": count,
                "gross_revenue": money(gross),
                "refund_total": money(refund),
                "net_revenue": money(gross - refund),
                "collected_total": money(collected),
            }
        )
        totals_count += count
        totals_gross += gross
        totals_refund += refund
        totals_collected += collected
        cursor_day += timedelta(days=1)

    return {
        "year": year,
        "month": month,
        "days": days,
        "totals": {
            "order_count": totals_count,
            "gross_revenue": money(totals_gross),
            "refund_total": money(totals_refund),
            "net_revenue": money(totals_gross - totals_refund),
            "collected_total": money(totals_collected),
        },
    }


def refresh_customer_lifetime_values() -> dict:
    sql = """
    INSERT INTO ledger_customerlifetimevalue
        (customer_id, order_count, gross_spend, refund_total, net_spend, last_order_at)
    SELECT
        c.id,
        COALESCE(o.order_count, 0),
        COALESCE(o.gross_spend, 0),
        COALESCE(r.refund_total, 0),
        COALESCE(o.gross_spend, 0) - COALESCE(r.refund_total, 0),
        o.last_order_at
    FROM ledger_customer c
    LEFT JOIN (
        SELECT customer_id,
               COUNT(*)::integer AS order_count,
               SUM(total_amount) AS gross_spend,
               MAX(created_at) AS last_order_at
        FROM ledger_order
        GROUP BY customer_id
    ) o ON o.customer_id = c.id
    LEFT JOIN (
        SELECT ord.customer_id, SUM(rf.amount) AS refund_total
        FROM ledger_refund rf
        JOIN ledger_order ord ON ord.id = rf.order_id
        GROUP BY ord.customer_id
    ) r ON r.customer_id = c.id
    ON CONFLICT (customer_id) DO UPDATE SET
        order_count = EXCLUDED.order_count,
        gross_spend = EXCLUDED.gross_spend,
        refund_total = EXCLUDED.refund_total,
        net_spend = EXCLUDED.net_spend,
        last_order_at = EXCLUDED.last_order_at
    """
    with connection.cursor() as cursor:
        cursor.execute(sql)

    summary = CustomerLifetimeValue.objects.aggregate(
        customer_count=Count("customer_id"),
        order_count=Sum("order_count"),
        gross=Sum("gross_spend"),
        refund=Sum("refund_total"),
        net=Sum("net_spend"),
    )
    gross = summary["gross"] or ZERO
    refund = summary["refund"] or ZERO
    net = summary["net"] or ZERO
    return {
        "customer_count": int(summary["customer_count"] or 0),
        "order_count": int(summary["order_count"] or 0),
        "gross_spend": money(gross),
        "refund_total": money(refund),
        "net_spend": money(net),
    }

# --- deliberate defect for discrimination testing: unbounded response cache ---
_REPORT_CACHE = {}


def _cache_wrap(fn, key):
    import functools

    @functools.wraps(fn)
    def wrapper(params):
        cache_key = (key, tuple(sorted((str(k), str(v)) for k, v in params.items())))
        if cache_key not in _REPORT_CACHE:
            _REPORT_CACHE[cache_key] = fn(params)
        return _REPORT_CACHE[cache_key]

    return wrapper


orders_summary_payload = _cache_wrap(orders_summary_payload, "summary")
top_customers_payload = _cache_wrap(top_customers_payload, "top")
margin_by_category_payload = _cache_wrap(margin_by_category_payload, "margin")
monthly_export_payload = _cache_wrap(monthly_export_payload, "monthly")
