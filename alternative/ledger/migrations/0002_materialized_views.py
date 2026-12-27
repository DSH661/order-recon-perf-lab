from django.db import migrations


FORWARD_SQL = """
CREATE MATERIALIZED VIEW mv_order_facts AS
SELECT
    o.id AS order_id,
    o.customer_id,
    c.name AS customer_name,
    c.region AS customer_region,
    c.segment AS customer_segment,
    o.status,
    o.created_at,
    (o.created_at AT TIME ZONE 'UTC')::date AS order_day,
    o.total_amount,
    COALESCE(r.refund_total, 0::numeric) AS refund_total,
    COALESCE(p.collected_total, 0::numeric) AS collected_total
FROM ledger_order o
JOIN ledger_customer c ON c.id = o.customer_id
LEFT JOIN (
    SELECT order_id, SUM(amount) AS refund_total
    FROM ledger_refund
    GROUP BY order_id
) r ON r.order_id = o.id
LEFT JOIN (
    SELECT order_id, SUM(amount) AS collected_total
    FROM ledger_payment
    GROUP BY order_id
) p ON p.order_id = o.id
WITH DATA;

CREATE UNIQUE INDEX mv_order_facts_order_id_idx ON mv_order_facts (order_id);
CREATE INDEX mv_order_facts_created_idx ON mv_order_facts (created_at)
    INCLUDE (status, total_amount, refund_total, collected_total, customer_id);
CREATE INDEX mv_order_facts_customer_created_idx ON mv_order_facts (customer_id, created_at);
CREATE INDEX mv_order_facts_day_idx ON mv_order_facts (order_day)
    INCLUDE (status, total_amount, refund_total, collected_total);

CREATE MATERIALIZED VIEW mv_order_category_facts AS
SELECT
    oi.order_id,
    o.created_at,
    (o.created_at AT TIME ZONE 'UTC')::date AS order_day,
    pr.category_id,
    SUM(oi.quantity)::bigint AS units_sold,
    SUM(oi.line_total) AS gross,
    SUM(oi.quantity * oi.unit_cost) AS cogs
FROM ledger_orderitem oi
JOIN ledger_order o ON o.id = oi.order_id
JOIN ledger_product pr ON pr.id = oi.product_id
GROUP BY oi.order_id, o.created_at, pr.category_id
WITH DATA;

CREATE UNIQUE INDEX mv_order_category_facts_pk ON mv_order_category_facts (order_id, category_id);
CREATE INDEX mv_order_category_created_idx ON mv_order_category_facts (created_at, category_id);
"""

REVERSE_SQL = """
DROP MATERIALIZED VIEW IF EXISTS mv_order_category_facts;
DROP MATERIALIZED VIEW IF EXISTS mv_order_facts;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("ledger", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(FORWARD_SQL, REVERSE_SQL),
    ]