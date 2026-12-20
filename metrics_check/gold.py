import time
from datetime import datetime, timezone

# all months are utc, a charge at 23:30 in new york can land in the next month here

REVENUE_SQL = """
DROP TABLE IF EXISTS monthly_revenue;
CREATE TABLE monthly_revenue AS
WITH sales AS (
    SELECT strftime('%Y-%m', created, 'unixepoch') AS month, currency,
           SUM(amount_captured) AS gross, COUNT(*) AS orders
    FROM charges
    WHERE status = 'succeeded' AND captured = 1
    GROUP BY 1, 2
),
money_back AS (
    SELECT strftime('%Y-%m', created, 'unixepoch') AS month, currency,
           SUM(amount) AS refunded
    FROM refunds
    WHERE status = 'succeeded'
    GROUP BY 1, 2
),
all_keys AS (
    SELECT month, currency FROM sales
    UNION
    SELECT month, currency FROM money_back
)
SELECT k.month, k.currency,
       ROUND(COALESCE(s.gross, 0), 2) AS gross,
       ROUND(COALESCE(b.refunded, 0), 2) AS refunded,
       ROUND(COALESCE(s.gross, 0) - COALESCE(b.refunded, 0), 2) AS net,
       COALESCE(s.orders, 0) AS orders,
       CASE WHEN s.orders > 0 THEN ROUND(s.gross / s.orders, 2) END AS aov
FROM all_keys k
LEFT JOIN sales s ON s.month = k.month AND s.currency = k.currency
LEFT JOIN money_back b ON b.month = k.month AND b.currency = k.currency
ORDER BY k.month, k.currency;
"""

SHOP_SQL = """
DROP TABLE IF EXISTS shop_monthly_sales;
CREATE TABLE shop_monthly_sales AS
WITH sales AS (
    SELECT strftime('%Y-%m', processed, 'unixepoch') AS month, currency,
           SUM(received) AS gross, COUNT(*) AS orders
    FROM shop_orders
    WHERE test = 0 AND financial_status IN ('PAID', 'PARTIALLY_PAID', 'PARTIALLY_REFUNDED', 'REFUNDED')
    GROUP BY 1, 2
),
money_back AS (
    SELECT strftime('%Y-%m', r.processed, 'unixepoch') AS month, r.currency,
           SUM(r.amount) AS refunded
    FROM shop_refunds r
    JOIN shop_orders o ON o.id = r.order_id
    WHERE o.test = 0
    GROUP BY 1, 2
),
all_keys AS (
    SELECT month, currency FROM sales
    UNION
    SELECT month, currency FROM money_back
)
SELECT k.month, k.currency,
       ROUND(COALESCE(s.gross, 0), 2) AS gross,
       ROUND(COALESCE(b.refunded, 0), 2) AS refunded,
       ROUND(COALESCE(s.gross, 0) - COALESCE(b.refunded, 0), 2) AS net,
       COALESCE(s.orders, 0) AS orders,
       CASE WHEN s.orders > 0 THEN ROUND(s.gross / s.orders, 2) END AS aov
FROM all_keys k
LEFT JOIN sales s ON s.month = k.month AND s.currency = k.currency
LEFT JOIN money_back b ON b.month = k.month AND b.currency = k.currency
ORDER BY k.month, k.currency;

DROP VIEW IF EXISTS revenue_by_source;
CREATE VIEW revenue_by_source AS
SELECT 'stripe' AS source, month, currency, gross, refunded, net, orders FROM monthly_revenue
UNION ALL
SELECT 'shopify', month, currency, gross, refunded, net, orders FROM shop_monthly_sales;
"""

ACTIVE_SQL = """
SELECT currency, COUNT(*), COALESCE(SUM(monthly_amount), 0)
FROM subscriptions
WHERE item_count > 0
  AND status NOT IN ('incomplete', 'incomplete_expired')
  AND start_date <= :at
  AND (ended_at IS NULL OR ended_at > :at)
  AND (trial_end IS NULL OR trial_end <= :at)
GROUP BY currency
"""

CHURN_SQL = """
SELECT currency, COUNT(*)
FROM subscriptions
WHERE item_count > 0
  AND status NOT IN ('incomplete', 'incomplete_expired')
  AND ended_at > :start AND ended_at <= :end
  AND start_date <= ended_at
  AND (trial_end IS NULL OR trial_end <= ended_at)
GROUP BY currency
"""


def month_bounds(month):
    year, mon = int(month[:4]), int(month[5:])
    start = datetime(year, mon, 1, tzinfo=timezone.utc)
    if mon == 12:
        nxt = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        nxt = datetime(year, mon + 1, 1, tzinfo=timezone.utc)
    return int(start.timestamp()) - 1, int(nxt.timestamp()) - 1


def all_months(db):
    row = db.execute("""
        SELECT MIN(t), MAX(t) FROM (
            SELECT created AS t FROM charges
            UNION ALL SELECT created FROM refunds
            UNION ALL SELECT start_date FROM subscriptions
        )
    """).fetchone()
    if row[0] is None:
        return []
    first = datetime.fromtimestamp(row[0], timezone.utc)
    last = datetime.fromtimestamp(row[1], timezone.utc)
    months = []
    year, mon = first.year, first.month
    while (year, mon) <= (last.year, last.month):
        months.append(f"{year}-{mon:02d}")
        mon += 1
        if mon == 13:
            year, mon = year + 1, 1
    return months


def build_subscriptions(db, now):
    db.execute("DROP TABLE IF EXISTS monthly_subscriptions")
    db.execute("""
        CREATE TABLE monthly_subscriptions (
            month TEXT, currency TEXT, active_start INTEGER, active_end INTEGER,
            mrr REAL, churned INTEGER, churn_rate REAL
        )
    """)
    for month in all_months(db):
        start, end = month_bounds(month)
        start, end = min(start, now), min(end, now)
        before = {r[0]: r[1] for r in db.execute(ACTIVE_SQL, {"at": start})}
        after = {r[0]: (r[1], r[2]) for r in db.execute(ACTIVE_SQL, {"at": end})}
        lost = {r[0]: r[1] for r in db.execute(CHURN_SQL, {"start": start, "end": end})}
        for currency in sorted(set(before) | set(after) | set(lost)):
            active_start = before.get(currency, 0)
            active_end, mrr = after.get(currency, (0, 0))
            churned = lost.get(currency, 0)
            rate = round(churned / active_start, 4) if active_start else None
            db.execute(
                "INSERT INTO monthly_subscriptions VALUES (?, ?, ?, ?, ?, ?, ?)",
                (month, currency, active_start, active_end, round(mrr, 2), churned, rate),
            )


def build(db, now=None):
    db.executescript(REVENUE_SQL)
    db.executescript(SHOP_SQL)
    build_subscriptions(db, now or int(time.time()))
    db.commit()
