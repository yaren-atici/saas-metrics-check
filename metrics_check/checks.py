from collections import Counter
from datetime import datetime, timezone

# fail = the numbers are wrong, warn = the numbers are right but easy to read wrong

HISTORY_SQL = """
CREATE TABLE IF NOT EXISTS dq_history (
    run_at TEXT, check_name TEXT, status TEXT, rows_found INTEGER, detail TEXT
)
"""


def result(name, level, rows, detail=""):
    status = "pass" if rows == 0 else level
    return {"check": name, "status": status, "rows": rows, "detail": detail}


def duplicate_ids(bronze):
    extra = 0
    ids = []
    for name, rows in bronze.items():
        counts = Counter(r["id"] for r in rows if isinstance(r, dict))
        for key, n in counts.items():
            if n > 1:
                extra += n - 1
                ids.append(key)
    return result("duplicate_ids", "fail", extra, ", ".join(ids[:5]))


def query_ids(db, sql):
    return [r[0] for r in db.execute(sql)]


def orphan_refunds(db):
    ids = query_ids(db, """
        SELECT r.id FROM refunds r
        LEFT JOIN charges c ON c.id = r.charge
        WHERE r.charge IS NOT NULL AND c.id IS NULL
    """)
    return result("orphan_refunds", "fail", len(ids), ", ".join(ids[:5]))


def refund_mismatch(db):
    ids = query_ids(db, """
        SELECT c.id FROM charges c
        LEFT JOIN (
            SELECT charge, SUM(amount) AS total FROM refunds
            WHERE status IN ('succeeded', 'pending') GROUP BY charge
        ) r ON r.charge = c.id
        WHERE ROUND(c.amount_refunded, 2) != ROUND(COALESCE(r.total, 0), 2)
    """)
    return result("refund_mismatch", "fail", len(ids), ", ".join(ids[:5]))


def over_refunded(db):
    ids = query_ids(db, """
        SELECT c.id FROM charges c
        JOIN refunds r ON r.charge = c.id AND r.status = 'succeeded'
        GROUP BY c.id, c.amount_captured
        HAVING ROUND(SUM(r.amount), 2) > ROUND(c.amount_captured, 2)
    """)
    return result("over_refunded", "fail", len(ids), ", ".join(ids[:5]))


def missing_price(db):
    ids = query_ids(db, "SELECT id FROM subscriptions WHERE item_count = 0 OR unpriced_items > 0")
    return result("missing_price", "fail", len(ids), ", ".join(ids[:5]))


def negative_amounts(db):
    ids = query_ids(db, """
        SELECT id FROM charges WHERE amount < 0
        UNION ALL
        SELECT id FROM refunds WHERE amount <= 0
    """)
    return result("negative_amounts", "fail", len(ids), ", ".join(ids[:5]))


def guest_charges(db):
    total, linkable = db.execute("""
        SELECT COUNT(DISTINCT c.id), COUNT(DISTINCT CASE WHEN cu.id IS NOT NULL THEN c.id END)
        FROM charges c
        LEFT JOIN customers cu ON cu.email = c.email
        WHERE c.status = 'succeeded' AND c.captured = 1 AND c.customer IS NULL
    """).fetchone()
    detail = f"{linkable} of {total} can be linked to a customer by email"
    return result("guest_charges", "warn", total, detail)


def mixed_currency(db):
    rows = db.execute("""
        SELECT currency, COUNT(*) FROM charges
        WHERE status = 'succeeded' AND captured = 1
        GROUP BY currency ORDER BY 2 DESC
    """).fetchall()
    if len(rows) <= 1:
        return result("mixed_currency", "warn", 0)
    others = sum(n for _, n in rows[1:])
    detail = ", ".join(f"{cur} {n}" for cur, n in rows)
    return result("mixed_currency", "warn", others, detail)


def refund_other_month(db):
    ids = query_ids(db, """
        SELECT r.id FROM refunds r
        JOIN charges c ON c.id = r.charge
        WHERE strftime('%Y-%m', r.created, 'unixepoch')
           != strftime('%Y-%m', c.created, 'unixepoch')
    """)
    detail = "these lower net revenue in the refund month, not the sale month"
    return result("refund_other_month", "warn", len(ids), detail if ids else "")


def refunds_without_charge(db):
    ids = query_ids(db, "SELECT id FROM refunds WHERE charge IS NULL")
    detail = "counted as refunded money but cannot be matched to a sale"
    return result("refunds_without_charge", "warn", len(ids), detail if ids else "")


def unsure_decimals(db):
    rows = db.execute("""
        SELECT DISTINCT currency FROM charges
        WHERE currency IN ('bhd', 'jod', 'kwd', 'omr', 'tnd')
    """).fetchall()
    names = [r[0] for r in rows]
    detail = "three decimal currency, amounts were divided by 100 and may be off"
    return result("unsure_decimals", "warn", len(names), (detail + ": " + ", ".join(names)) if names else "")


def not_fully_captured(db):
    ids = query_ids(db, """
        SELECT id FROM charges
        WHERE status = 'succeeded' AND (captured = 0 OR amount_captured < amount)
    """)
    detail = "only the captured part is counted as revenue"
    return result("not_fully_captured", "warn", len(ids), detail if ids else "")


def disputed_charges(db):
    ids = query_ids(db, "SELECT id FROM charges WHERE disputed = 1")
    detail = "still counted as revenue, the money may be taken back"
    return result("disputed_charges", "warn", len(ids), detail if ids else "")


def discounted_subscriptions(db):
    ids = query_ids(db, "SELECT id FROM subscriptions WHERE has_discount = 1")
    detail = "mrr uses list price, discounts are not taken off"
    return result("discounted_subscriptions", "warn", len(ids), detail if ids else "")


def not_collecting(db):
    ids = query_ids(db, """
        SELECT id FROM subscriptions
        WHERE status IN ('past_due', 'unpaid', 'paused')
    """)
    detail = "still counted in mrr, payment is not coming in right now"
    return result("not_collecting", "warn", len(ids), detail if ids else "")


def shop_refund_mismatch(db):
    names = query_ids(db, """
        SELECT o.name FROM shop_orders o
        LEFT JOIN (SELECT order_id, SUM(amount) AS total FROM shop_refunds GROUP BY order_id) r
          ON r.order_id = o.id
        WHERE ROUND(o.refunded, 2) != ROUND(COALESCE(r.total, 0), 2)
    """)
    return result("shop_refund_mismatch", "fail", len(names), ", ".join(names[:5]))


def shop_net_mismatch(db):
    names = query_ids(db, """
        SELECT name FROM shop_orders
        WHERE ROUND(received - refunded, 2) != ROUND(net_payment, 2)
    """)
    return result("shop_net_mismatch", "fail", len(names), ", ".join(names[:5]))


def shop_test_orders(db):
    names = query_ids(db, "SELECT name FROM shop_orders WHERE test = 1")
    detail = "left out of every number"
    return result("shop_test_orders", "warn", len(names), detail if names else "")


def shop_not_paid(db):
    names = query_ids(db, """
        SELECT name FROM shop_orders
        WHERE test = 0 AND (financial_status IS NULL OR financial_status IN
              ('PENDING', 'AUTHORIZED', 'EXPIRED', 'VOIDED'))
    """)
    detail = "no money received yet, not counted as sales"
    return result("shop_not_paid", "warn", len(names), detail if names else "")


def shop_cancelled(db):
    names = query_ids(db, """
        SELECT name FROM shop_orders
        WHERE cancelled IS NOT NULL AND test = 0 AND ROUND(received - refunded, 2) > 0
    """)
    detail = "cancelled but not fully refunded, the money kept is still counted"
    return result("shop_cancelled", "warn", len(names), detail if names else "")


def shop_backdated(db):
    names = query_ids(db, """
        SELECT name FROM shop_orders
        WHERE strftime('%Y-%m', processed, 'unixepoch') != strftime('%Y-%m', created, 'unixepoch')
    """)
    detail = "counted in the processed month, not the month they were created"
    return result("shop_backdated", "warn", len(names), detail if names else "")


def shop_history_window(db):
    scopes = query_ids(db, "SELECT handle FROM shop_scopes")
    if "read_all_orders" in scopes:
        return result("shop_history_window", "warn", 0)
    detail = "no read_all_orders scope, orders created over 60 days ago are silently missing"
    return result("shop_history_window", "warn", 1, detail)


def run_all(db, bronze):
    results = [duplicate_ids(bronze)]
    if "charges" in bronze:
        results += [
            orphan_refunds(db),
            refund_mismatch(db),
            over_refunded(db),
            missing_price(db),
            negative_amounts(db),
            guest_charges(db),
            mixed_currency(db),
            refund_other_month(db),
            refunds_without_charge(db),
            unsure_decimals(db),
            not_fully_captured(db),
            disputed_charges(db),
            discounted_subscriptions(db),
            not_collecting(db),
        ]
    if "shopify_orders" in bronze:
        results += [
            shop_refund_mismatch(db),
            shop_net_mismatch(db),
            shop_test_orders(db),
            shop_not_paid(db),
            shop_cancelled(db),
            shop_backdated(db),
            shop_history_window(db),
        ]
    run_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute(HISTORY_SQL)
    for r in results:
        db.execute("INSERT INTO dq_history VALUES (?, ?, ?, ?, ?)",
                   (run_at, r["check"], r["status"], r["rows"], r["detail"]))
    db.commit()
    return results
