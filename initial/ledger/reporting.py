from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from decimal import Decimal, ROUND_HALF_UP

from rest_framework.exceptions import ValidationError
from django.db.models import Count, Sum

from .models import Category, Customer, CustomerLifetimeValue, Order, Product

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
DEFAULT_DATE_FROM = date(2026, 1, 1)
DEFAULT_DATE_TO = date(2026, 3, 31)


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
    orders = list(Order.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt).order_by("id"))

    order_count = len(orders)
    gross = ZERO
    refund_total = ZERO
    by_status = defaultdict(lambda: {"order_count": 0, "gross": ZERO, "refund": ZERO})
    by_region = defaultdict(lambda: {"order_count": 0, "gross": ZERO, "refund": ZERO})

    for order in orders:
        customer = order.customer
        order_refund = sum((refund.amount for refund in order.refunds.all()), ZERO)
        gross += order.total_amount
        refund_total += order_refund

        st = by_status[order.status]
        st["order_count"] += 1
        st["gross"] += order.total_amount
        st["refund"] += order_refund

        reg = by_region[customer.region]
        reg["order_count"] += 1
        reg["gross"] += order.total_amount
        reg["refund"] += order_refund

    status_rows = []
    for status in sorted(by_status):
        item = by_status[status]
        status_rows.append(
            {
                "status": status,
                "order_count": item["order_count"],
                "gross_revenue": money(item["gross"]),
                "refund_total": money(item["refund"]),
                "net_revenue": money(item["gross"] - item["refund"]),
            }
        )

    region_rows = []
    for region in sorted(by_region):
        item = by_region[region]
        region_rows.append(
            {
                "region": region,
                "order_count": item["order_count"],
                "gross_revenue": money(item["gross"]),
                "refund_total": money(item["refund"]),
                "net_revenue": money(item["gross"] - item["refund"]),
            }
        )

    average = (gross / order_count) if order_count else ZERO
    return {
        "date_from": date_from,
        "date_to": date_to,
        "order_count": order_count,
        "gross_revenue": money(gross),
        "refund_total": money(refund_total),
        "net_revenue": money(gross - refund_total),
        "average_order_value": money(average),
        "by_status": status_rows,
        "by_region": region_rows,
    }


def top_customers_payload(params) -> dict:
    date_from, date_to, start_dt, end_dt = parse_date_range(params)
    limit = parse_limit(params, default=20, maximum=100)
    orders = list(Order.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt).order_by("id"))

    customers = {}
    for order in orders:
        customer = order.customer
        bucket = customers.setdefault(
            customer.id,
            {
                "customer_id": customer.id,
                "name": customer.name,
                "region": customer.region,
                "segment": customer.segment,
                "order_count": 0,
                "gross": ZERO,
                "refund": ZERO,
            },
        )
        bucket["order_count"] += 1
        bucket["gross"] += order.total_amount
        bucket["refund"] += sum((refund.amount for refund in order.refunds.all()), ZERO)

    ranked = sorted(
        customers.values(),
        key=lambda row: (-(row["gross"] - row["refund"]), row["customer_id"]),
    )[:limit]

    results = []
    for index, row in enumerate(ranked, start=1):
        results.append(
            {
                "rank": index,
                "customer_id": row["customer_id"],
                "name": row["name"],
                "region": row["region"],
                "segment": row["segment"],
                "order_count": row["order_count"],
                "gross_spend": money(row["gross"]),
                "refund_total": money(row["refund"]),
                "net_spend": money(row["gross"] - row["refund"]),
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
    categories = list(Category.objects.order_by("id"))
    stats = {
        category.id: {
            "category_id": category.id,
            "category": category.name,
            "units_sold": 0,
            "order_ids": set(),
            "gross": ZERO,
            "cogs": ZERO,
        }
        for category in categories
    }
    products = {
        product.id: product for product in Product.objects.select_related("category").order_by("id")
    }
    orders = list(Order.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt).order_by("id"))

    for order in orders:
        for item in order.items.all():
            product = products[item.product_id]
            category_id = product.category_id
            bucket = stats[category_id]
            bucket["units_sold"] += item.quantity
            bucket["order_ids"].add(order.id)
            bucket["gross"] += item.line_total
            bucket["cogs"] += Decimal(item.quantity) * item.unit_cost

    ranked = sorted(
        stats.values(),
        key=lambda row: (-(row["gross"] - row["cogs"]), row["category_id"]),
    )
    results = []
    for row in ranked:
        gross_margin = row["gross"] - row["cogs"]
        margin_pct = (gross_margin / row["gross"] * Decimal("100")) if row["gross"] else ZERO
        results.append(
            {
                "category_id": row["category_id"],
                "category": row["category"],
                "units_sold": row["units_sold"],
                "order_count": len(row["order_ids"]),
                "gross_revenue": money(row["gross"]),
                "cogs": money(row["cogs"]),
                "gross_margin": money(gross_margin),
                "margin_pct": money(margin_pct),
            }
        )
    return {
        "date_from": date_from,
        "date_to": date_to,
        "results": results,
    }


def monthly_export_payload(params) -> dict:
    year, month, start_dt, end_dt = parse_month(params)
    days = []
    totals = {
        "order_count": 0,
        "gross": ZERO,
        "refund": ZERO,
        "collected": ZERO,
    }
    cursor_day = start_dt
    while cursor_day < end_dt:
        next_day = cursor_day + timedelta(days=1)
        day_orders = list(
            Order.objects.filter(created_at__gte=cursor_day, created_at__lt=next_day).order_by("id")
        )
        day_gross = ZERO
        day_refund = ZERO
        day_collected = ZERO
        for order in day_orders:
            day_gross += order.total_amount
            day_refund += sum((refund.amount for refund in order.refunds.all()), ZERO)
            day_collected += sum((payment.amount for payment in order.payments.all()), ZERO)

        days.append(
            {
                "date": cursor_day.date().isoformat(),
                "order_count": len(day_orders),
                "gross_revenue": money(day_gross),
                "refund_total": money(day_refund),
                "net_revenue": money(day_gross - day_refund),
                "collected_total": money(day_collected),
            }
        )
        totals["order_count"] += len(day_orders)
        totals["gross"] += day_gross
        totals["refund"] += day_refund
        totals["collected"] += day_collected
        cursor_day = next_day

    return {
        "year": year,
        "month": month,
        "days": days,
        "totals": {
            "order_count": totals["order_count"],
            "gross_revenue": money(totals["gross"]),
            "refund_total": money(totals["refund"]),
            "net_revenue": money(totals["gross"] - totals["refund"]),
            "collected_total": money(totals["collected"]),
        },
    }


def refresh_customer_lifetime_values() -> dict:
    processed = 0
    for customer in Customer.objects.order_by("id").iterator(chunk_size=500):
        order_rows = list(Order.objects.filter(customer=customer).order_by("id"))
        gross = sum((order.total_amount for order in order_rows), ZERO)
        refund_total = ZERO
        for order in order_rows:
            refund_total += sum((refund.amount for refund in order.refunds.all()), ZERO)
        last_order_at = max((order.created_at for order in order_rows), default=None)
        net = gross - refund_total
        row, _ = CustomerLifetimeValue.objects.get_or_create(
            customer=customer,
            defaults={
                "order_count": len(order_rows),
                "gross_spend": gross,
                "refund_total": refund_total,
                "net_spend": net,
                "last_order_at": last_order_at,
            },
        )
        row.order_count = len(order_rows)
        row.gross_spend = gross
        row.refund_total = refund_total
        row.net_spend = net
        row.last_order_at = last_order_at
        row.save()
        processed += 1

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