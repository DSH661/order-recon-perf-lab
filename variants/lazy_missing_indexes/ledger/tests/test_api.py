from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db.models import Sum
from rest_framework.test import APIClient

from ledger.models import (
    Category,
    Customer,
    CustomerLifetimeValue,
    Order,
    OrderItem,
    Refund,
)
from ledger.reporting import money

FULL_RANGE = "date_from=2025-01-01&date_to=2026-12-31"


@pytest.fixture
def seeded(db):
    call_command("seed_data", orders=240, customers=30, seed=7, verbosity=0)


@pytest.fixture
def api():
    return APIClient()


@pytest.mark.django_db
def test_health_endpoint(api):
    response = api.get("/api/health/")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "order-recon-reports",
        "schema_version": "1.0",
    }
    assert "X-DB-Query-Count" in response


@pytest.mark.django_db
def test_orders_summary_totals_match_database(api, seeded):
    response = api.get(f"/api/reports/orders-summary/?{FULL_RANGE}")
    assert response.status_code == 200
    assert "X-DB-Query-Count" in response
    body = response.json()
    assert body["order_count"] == 240
    gross = Order.objects.aggregate(v=Sum("total_amount"))["v"]
    refunds = Refund.objects.aggregate(v=Sum("amount"))["v"]
    assert body["gross_revenue"] == f"{gross:.2f}"
    assert body["refund_total"] == f"{refunds:.2f}"
    assert body["net_revenue"] == f"{(gross - refunds):.2f}"
    assert body["average_order_value"] == money(gross / Decimal("240"))


@pytest.mark.django_db
def test_orders_summary_breakdowns_sum_to_totals(api, seeded):
    body = api.get(f"/api/reports/orders-summary/?{FULL_RANGE}").json()
    assert sum(row["order_count"] for row in body["by_status"]) == body["order_count"]
    assert sum(Decimal(row["gross_revenue"]) for row in body["by_status"]) == Decimal(
        body["gross_revenue"]
    )
    assert sum(row["order_count"] for row in body["by_region"]) == body["order_count"]
    assert sum(Decimal(row["refund_total"]) for row in body["by_region"]) == Decimal(
        body["refund_total"]
    )
    assert [row["status"] for row in body["by_status"]] == [
        "completed",
        "paid",
        "refunded",
    ]
    assert [row["region"] for row in body["by_region"]] == sorted(
        row["region"] for row in body["by_region"]
    )


@pytest.mark.django_db
def test_orders_summary_empty_range_is_zero(api, seeded):
    body = api.get(
        "/api/reports/orders-summary/?date_from=2024-01-01&date_to=2024-01-31"
    ).json()
    assert body["order_count"] == 0
    assert body["gross_revenue"] == "0.00"
    assert body["refund_total"] == "0.00"
    assert body["net_revenue"] == "0.00"
    assert body["average_order_value"] == "0.00"
    assert body["by_status"] == []
    assert body["by_region"] == []


@pytest.mark.django_db
def test_top_customers_limit_and_sorting(api, seeded):
    response = api.get(f"/api/reports/top-customers/?limit=5&{FULL_RANGE}")
    assert response.status_code == 200
    body = response.json()
    assert body["limit"] == 5
    assert len(body["results"]) == 5
    nets = [Decimal(row["net_spend"]) for row in body["results"]]
    assert nets == sorted(nets, reverse=True)
    assert [row["rank"] for row in body["results"]] == [1, 2, 3, 4, 5]


@pytest.mark.django_db
def test_top_customers_fields_are_consistent(api, seeded):
    body = api.get(f"/api/reports/top-customers/?limit=20&{FULL_RANGE}").json()
    assert 0 < len(body["results"]) <= 20
    for row in body["results"]:
        expected = Decimal(row["gross_spend"]) - Decimal(row["refund_total"])
        assert Decimal(row["net_spend"]) == expected
        assert row["order_count"] > 0
        customer = Customer.objects.get(id=row["customer_id"])
        assert row["name"] == customer.name
        assert row["region"] == customer.region


@pytest.mark.django_db
def test_margin_by_category_totals_match_database(api, seeded):
    body = api.get(f"/api/reports/margin-by-category/?{FULL_RANGE}").json()
    assert len(body["results"]) == Category.objects.count() == 24
    gross_from_items = sum(
        Decimal(row["gross_revenue"]) for row in body["results"]
    )
    db_gross = OrderItem.objects.aggregate(v=Sum("line_total"))["v"]
    assert gross_from_items == db_gross
    for row in body["results"]:
        assert Decimal(row["gross_margin"]) == Decimal(row["gross_revenue"]) - Decimal(
            row["cogs"]
        )
        if Decimal(row["gross_revenue"]) > 0:
            pct = money(
                Decimal(row["gross_margin"]) / Decimal(row["gross_revenue"]) * 100
            )
            assert row["margin_pct"] == pct


@pytest.mark.django_db
def test_margin_by_category_empty_range_zero(api, seeded):
    body = api.get(
        "/api/reports/margin-by-category/?date_from=2024-01-01&date_to=2024-01-31"
    ).json()
    assert len(body["results"]) == 24
    assert all(row["units_sold"] == 0 for row in body["results"])
    assert all(row["gross_revenue"] == "0.00" for row in body["results"])
    assert all(row["margin_pct"] == "0.00" for row in body["results"])


@pytest.mark.django_db
def test_monthly_export_days_and_totals(api, seeded):
    body = api.get("/api/reports/monthly-export/?year=2026&month=2").json()
    assert body["year"] == 2026 and body["month"] == 2
    assert len(body["days"]) == 28
    assert body["days"][0]["date"] == "2026-02-01"
    assert body["days"][-1]["date"] == "2026-02-28"
    assert body["totals"]["order_count"] == sum(
        row["order_count"] for row in body["days"]
    )
    assert Decimal(body["totals"]["gross_revenue"]) == sum(
        Decimal(row["gross_revenue"]) for row in body["days"]
    )
    assert Decimal(body["totals"]["collected_total"]) == sum(
        Decimal(row["collected_total"]) for row in body["days"]
    )


@pytest.mark.django_db
def test_monthly_export_rejects_invalid_month(api, seeded):
    response = api.get("/api/reports/monthly-export/?year=2026&month=13")
    assert response.status_code == 400
    response = api.get("/api/reports/monthly-export/?year=abc&month=3")
    assert response.status_code == 400


@pytest.mark.django_db
def test_orders_list_pagination_shape(api, seeded):
    page1 = api.get("/api/orders/?page=1&page_size=5").json()
    page2 = api.get("/api/orders/?page=2&page_size=5").json()
    assert page1["count"] == 240
    assert page1["page"] == 1 and page1["page_size"] == 5
    assert page1["total_pages"] == 48
    assert len(page1["results"]) == 5
    ids1 = {row["id"] for row in page1["results"]}
    ids2 = {row["id"] for row in page2["results"]}
    assert ids1.isdisjoint(ids2)
    for row in page1["results"]:
        assert set(row) == {
            "id",
            "order_no",
            "status",
            "created_at",
            "total_amount",
            "customer",
            "items",
            "payments",
            "refunds",
        }
        assert len(row["items"]) == 3


@pytest.mark.django_db
def test_orders_list_status_filter_and_ordering(api, seeded):
    body = api.get("/api/orders/?page=1&page_size=100&status=refunded").json()
    assert body["count"] == Order.objects.filter(status="refunded").count()
    assert all(row["status"] == "refunded" for row in body["results"])
    keys = [(row["created_at"], row["id"]) for row in body["results"]]
    assert keys == sorted(keys, reverse=True)
    invalid = api.get("/api/orders/?status=unknown")
    assert invalid.status_code == 400


@pytest.mark.django_db
def test_refresh_builds_customer_lifetime_values(api, seeded):
    assert CustomerLifetimeValue.objects.count() == 0
    response = api.post("/api/reports/refresh/")
    assert response.status_code == 200
    body = response.json()
    assert body["customer_count"] == 30
    assert body["order_count"] == 240
    assert CustomerLifetimeValue.objects.count() == 30
    gross = Order.objects.aggregate(v=Sum("total_amount"))["v"]
    refunds = Refund.objects.aggregate(v=Sum("amount"))["v"]
    assert body["gross_spend"] == f"{gross:.2f}"
    assert body["refund_total"] == f"{refunds:.2f}"
    assert body["net_spend"] == f"{(gross - refunds):.2f}"
    second = api.post("/api/reports/refresh/")
    assert second.status_code == 200
    assert CustomerLifetimeValue.objects.count() == 30
    assert second.json() == body


@pytest.mark.django_db
def test_invalid_parameters_return_400(api, seeded):
    for url in [
        "/api/reports/orders-summary/?date_from=2026-02-30",
        "/api/reports/orders-summary/?date_from=2026-03-01&date_to=2026-02-01",
        "/api/reports/top-customers/?limit=0",
        "/api/reports/top-customers/?limit=101",
        "/api/orders/?page=0",
        "/api/orders/?page=1&page_size=101",
    ]:
        assert api.get(url).status_code == 400, url