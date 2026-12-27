from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import connection
from django.utils.text import slugify

CATEGORY_NAMES = [
    "Audio",
    "Books",
    "Cameras",
    "Clothing",
    "Computers",
    "Cookware",
    "Cycling",
    "Fitness",
    "Furniture",
    "Gaming",
    "Garden",
    "Grocery",
    "Health",
    "Home Decor",
    "Jewelry",
    "Kitchen",
    "Lighting",
    "Mobile",
    "Office",
    "Outdoors",
    "Pet Supplies",
    "Shoes",
    "Toys",
    "Watches",
]
FIRST_NAMES = [
    "Avery", "Blake", "Casey", "Drew", "Ellis", "Finley", "Gray", "Harper",
    "Indigo", "Jordan", "Kai", "Logan", "Marlow", "Noor", "Oakley", "Parker",
    "Quinn", "Riley", "Sage", "Taylor", "Uma", "Vale", "Wren", "Xander",
    "Yuki", "Zane", "Aria", "Cameron", "Dakota", "Emery", "Frankie", "Skyler",
]
LAST_NAMES = [
    "Adams", "Bennett", "Carter", "Diaz", "Evans", "Foster", "Garcia", "Hayes",
    "Ibrahim", "Jensen", "Kim", "Lopez", "Morgan", "Nguyen", "Owens", "Patel",
    "Quinn", "Reyes", "Singh", "Turner", "Usman", "Vargas", "Walker", "Xu",
    "Young", "Zamora", "Aster", "Brooks", "Chen", "Dalton", "Ellis", "Ford",
]
REGIONS = ["Central", "East", "North", "South", "West"]
SEGMENTS = ["Consumer", "Enterprise", "SMB"]
PAYMENT_METHODS = ["card", "bank_transfer", "wallet"]
REFUND_REASONS = ["damaged", "late_delivery", "duplicate", "customer_return", "billing_error"]

START_AT = datetime(2025, 1, 1, 0, 0, 0, tzinfo=dt_timezone.utc)
END_AT = datetime(2027, 1, 1, 0, 0, 0, tzinfo=dt_timezone.utc)


def cents_to_decimal(cents: int) -> Decimal:
    return (Decimal(cents) / Decimal(100)).quantize(Decimal("0.01"))


class Command(BaseCommand):
    help = "Seed the deterministic synthetic order-reconciliation dataset using PostgreSQL COPY."

    def add_arguments(self, parser):
        parser.add_argument("--seed", type=int, default=20260317)
        parser.add_argument("--orders", type=int, default=50000)
        parser.add_argument("--customers", type=int, default=8000)

    def handle(self, *args, **options):
        seed = int(options["seed"])
        n_orders = int(options["orders"])
        n_customers = int(options["customers"])
        if n_orders < 5 or n_customers < 1:
            raise ValueError("orders must be >= 5 and customers >= 1")

        rng = random.Random(seed)

        categories = []
        for idx, name in enumerate(CATEGORY_NAMES, start=1):
            categories.append((idx, name, slugify(name)))

        products = []
        product_by_id = {}
        product_id = 0
        for cat_id, cat_name, _ in categories:
            for offset in range(1, 11):
                product_id += 1
                sku = f"SKU-{cat_id:02d}-{offset:02d}"
                name = f"{cat_name} Item {offset:02d}"
                price_cents = rng.randint(500, 30000)
                cost_pct = rng.randint(55, 85)
                cost_cents = max(1, (price_cents * cost_pct + 50) // 100)
                row = (
                    product_id,
                    sku,
                    name,
                    cat_id,
                    cents_to_decimal(price_cents),
                    cents_to_decimal(cost_cents),
                    True,
                )
                products.append(row)
                product_by_id[product_id] = (sku, name, cat_id, price_cents, cost_cents)

        customers = []
        for cid in range(1, n_customers + 1):
            first = FIRST_NAMES[(cid - 1) % len(FIRST_NAMES)]
            last = LAST_NAMES[((cid - 1) // len(FIRST_NAMES)) % len(LAST_NAMES)]
            name = f"{first} {last}"
            email = f"customer{cid:05d}@example.test"
            region = REGIONS[(cid - 1) % len(REGIONS)]
            segment = SEGMENTS[((cid - 1) // len(REGIONS)) % len(SEGMENTS)]
            created_at = datetime(2024, 1, 1, tzinfo=dt_timezone.utc) + timedelta(
                days=((cid - 1) * 17) % 700, hours=(cid - 1) % 24
            )
            customers.append((cid, name, email, region, segment, created_at))

        order_rows = []
        order_items = []
        order_meta = {}
        item_id = 0
        span_seconds = (END_AT - START_AT).total_seconds()
        step_seconds = span_seconds / n_orders

        statuses = ["paid", "completed", "refunded"]
        status_weights = [60, 32, 8]

        for oid in range(1, n_orders + 1):
            created_at = START_AT + timedelta(
                seconds=int(round((oid - 1) * step_seconds))
            )
            customer_id = ((oid - 1) % n_customers) + 1
            status = rng.choices(statuses, weights=status_weights, k=1)[0]
            chosen = rng.sample(range(1, 241), 3)
            subtotal_cents = 0
            for pid in chosen:
                sku, name, cat_id, price_cents, cost_cents = product_by_id[pid]
                quantity = rng.randint(1, 4)
                line_cents = price_cents * quantity
                subtotal_cents += line_cents
                item_id += 1
                order_items.append(
                    (
                        item_id,
                        oid,
                        pid,
                        quantity,
                        cents_to_decimal(price_cents),
                        cents_to_decimal(cost_cents),
                        cents_to_decimal(line_cents),
                    )
                )
            shipping_cents = rng.choice([0, 0, 499, 999])
            discount_pct = rng.choice([0, 0, 5, 10])
            discount_cents = (subtotal_cents * discount_pct + 50) // 100
            total_cents = subtotal_cents + shipping_cents - discount_cents
            order_no = f"ORD-{oid:06d}"
            order_rows.append(
                (
                    oid,
                    order_no,
                    customer_id,
                    status,
                    created_at,
                    cents_to_decimal(shipping_cents),
                    cents_to_decimal(discount_cents),
                    cents_to_decimal(total_cents),
                    "USD",
                )
            )
            order_meta[oid] = (status, total_cents, created_at)

        payment_rows = []
        payment_id = 0
        for order_row in order_rows:
            oid = order_row[0]
            total_cents = int(Decimal(order_row[7]) * 100)
            created_at = order_row[4]
            method = rng.choice(PAYMENT_METHODS)
            paid_at = created_at + timedelta(minutes=rng.randint(2, 180))
            if oid % 5 == 0:
                first_cents = (total_cents * 40 + 50) // 100
                second_cents = total_cents - first_cents
                payment_id += 1
                payment_rows.append(
                    (
                        payment_id,
                        oid,
                        cents_to_decimal(first_cents),
                        method,
                        "succeeded",
                        paid_at,
                    )
                )
                payment_id += 1
                payment_rows.append(
                    (
                        payment_id,
                        oid,
                        cents_to_decimal(second_cents),
                        method,
                        "succeeded",
                        paid_at + timedelta(hours=1),
                    )
                )
            else:
                payment_id += 1
                payment_rows.append(
                    (
                        payment_id,
                        oid,
                        cents_to_decimal(total_cents),
                        method,
                        "succeeded",
                        paid_at,
                    )
                )

        refund_count = min(n_orders, int(round(n_orders * 0.24)))
        refund_order_ids = sorted(rng.sample(range(1, n_orders + 1), refund_count))
        refund_rows = []
        for refund_id, oid in enumerate(refund_order_ids, start=1):
            status, total_cents, created_at = order_meta[oid]
            if status == "refunded":
                amount_cents = total_cents
            else:
                pct = rng.randint(15, 50)
                amount_cents = max(1, (total_cents * pct + 50) // 100)
            refunded_at = created_at + timedelta(
                days=rng.randint(1, 20), minutes=rng.randint(0, 1439)
            )
            reason = rng.choice(REFUND_REASONS)
            refund_rows.append(
                (
                    refund_id,
                    oid,
                    cents_to_decimal(amount_cents),
                    reason,
                    "completed",
                    refunded_at,
                )
            )

        with connection.cursor() as cursor:
            cursor.execute(
                "TRUNCATE TABLE ledger_customerlifetimevalue, ledger_refund, "
                "ledger_payment, ledger_orderitem, ledger_order, ledger_product, "
                "ledger_category, ledger_customer RESTART IDENTITY CASCADE"
            )

            with cursor.copy(
                "COPY ledger_customer (id, name, email, region, segment, created_at) FROM STDIN"
            ) as copy:
                for row in customers:
                    copy.write_row(row)

            with cursor.copy(
                "COPY ledger_category (id, name, slug) FROM STDIN"
            ) as copy:
                for row in categories:
                    copy.write_row(row)

            with cursor.copy(
                "COPY ledger_product (id, sku, name, category_id, unit_price, unit_cost, is_active) FROM STDIN"
            ) as copy:
                for row in products:
                    copy.write_row(row)

            with cursor.copy(
                "COPY ledger_order (id, order_no, customer_id, status, created_at, "
                "shipping_fee, discount_amount, total_amount, currency) FROM STDIN"
            ) as copy:
                for row in order_rows:
                    copy.write_row(row)

            with cursor.copy(
                "COPY ledger_orderitem (id, order_id, product_id, quantity, unit_price, "
                "unit_cost, line_total) FROM STDIN"
            ) as copy:
                for row in order_items:
                    copy.write_row(row)

            with cursor.copy(
                "COPY ledger_payment (id, order_id, amount, method, status, paid_at) FROM STDIN"
            ) as copy:
                for row in payment_rows:
                    copy.write_row(row)

            with cursor.copy(
                "COPY ledger_refund (id, order_id, amount, reason, status, refunded_at) FROM STDIN"
            ) as copy:
                for row in refund_rows:
                    copy.write_row(row)

            for table in [
                "ledger_customer",
                "ledger_category",
                "ledger_product",
                "ledger_order",
                "ledger_orderitem",
                "ledger_payment",
                "ledger_refund",
            ]:
                cursor.execute(
                    f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {table}), 1), true)"
                )

            for table in [
                "ledger_customer",
                "ledger_category",
                "ledger_product",
                "ledger_order",
                "ledger_orderitem",
                "ledger_payment",
                "ledger_refund",
            ]:
                if connection.in_atomic_block:
                    # VACUUM is illegal inside a transaction (e.g. pytest-django
                    # TestCase); plain ANALYZE is allowed there and keeps stats fresh.
                    cursor.execute(f"ANALYZE {table}")
                else:
                    cursor.execute(f"VACUUM (ANALYZE) {table}")
            cursor.execute("REFRESH MATERIALIZED VIEW mv_order_facts")
            cursor.execute("REFRESH MATERIALIZED VIEW mv_order_category_facts")
            cursor.execute("ANALYZE mv_order_facts")
            cursor.execute("ANALYZE mv_order_category_facts")

        summary = {
            "seed": seed,
            "customers": len(customers),
            "categories": len(categories),
            "products": len(products),
            "orders": len(order_rows),
            "order_items": len(order_items),
            "payments": len(payment_rows),
            "refunds": len(refund_rows),
        }
        self.stdout.write("SEED_SUMMARY=" + json.dumps(summary, sort_keys=True))