import math
import sqlite3
from datetime import datetime

# stripe sends amounts in the smallest unit (cents), except these currencies which have no decimals

ZERO_DECIMAL = {
    "bif", "clp", "djf", "gnf", "jpy", "kmf", "krw", "mga",
    "pyg", "rwf", "vnd", "vuv", "xaf", "xof", "xpf",
}

TABLES = """
DROP TABLE IF EXISTS customers;
DROP TABLE IF EXISTS subscriptions;
DROP TABLE IF EXISTS charges;
DROP TABLE IF EXISTS refunds;
DROP TABLE IF EXISTS shop_orders;
DROP TABLE IF EXISTS shop_refunds;
DROP TABLE IF EXISTS shop_scopes;
CREATE TABLE customers (id TEXT PRIMARY KEY, email TEXT, created INTEGER);
CREATE TABLE subscriptions (
    id TEXT PRIMARY KEY, customer TEXT, status TEXT, currency TEXT,
    start_date INTEGER, trial_end INTEGER, ended_at INTEGER,
    monthly_amount REAL, item_count INTEGER, unpriced_items INTEGER, has_discount INTEGER
);
CREATE TABLE charges (
    id TEXT PRIMARY KEY, customer TEXT, email TEXT, amount REAL, amount_captured REAL,
    amount_refunded REAL, currency TEXT, status TEXT, captured INTEGER,
    disputed INTEGER, created INTEGER
);
CREATE TABLE refunds (
    id TEXT PRIMARY KEY, charge TEXT, amount REAL, currency TEXT,
    status TEXT, created INTEGER
);
CREATE TABLE shop_orders (
    id TEXT PRIMARY KEY, name TEXT, created INTEGER, processed INTEGER, cancelled INTEGER,
    test INTEGER, financial_status TEXT, currency TEXT, customer TEXT,
    total REAL, received REAL, refunded REAL, net_payment REAL
);
CREATE TABLE shop_refunds (
    id TEXT PRIMARY KEY, order_id TEXT, processed INTEGER, amount REAL, currency TEXT
);
CREATE TABLE shop_scopes (handle TEXT PRIMARY KEY);
"""

MONTHS_PER_INTERVAL = {"day": 12 / 365, "week": 12 / 52, "month": 1, "year": 12}


def to_major(amount, currency):
    if amount is None:
        return None
    if currency.lower() in ZERO_DECIMAL:
        return float(amount)
    return amount / 100


def monthly_amount(sub):
    total = 0
    unpriced = 0
    currency = sub.get("currency") or "usd"
    for item in sub["items"]["data"]:
        price = item.get("price") or {}
        recurring = price.get("recurring") or {}
        if price.get("unit_amount") is None or recurring.get("usage_type") == "metered":
            unpriced += 1
            continue
        months = MONTHS_PER_INTERVAL[recurring.get("interval", "month")]
        months = months * (recurring.get("interval_count") or 1)
        quantity = item.get("quantity")
        if quantity is None:
            quantity = 1
        total += to_major(price["unit_amount"] * quantity, currency) / months
    if sub["items"].get("has_more"):
        unpriced += 1
    return total, unpriced


def load(db, bronze):
    db.executescript(TABLES)

    for c in bronze.get("customers", []):
        email = (c.get("email") or "").lower() or None
        db.execute("INSERT OR IGNORE INTO customers VALUES (?, ?, ?)",
                   (c["id"], email, c["created"]))

    for s in bronze.get("subscriptions", []):
        amount, unpriced = monthly_amount(s)
        db.execute(
            "INSERT OR IGNORE INTO subscriptions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (s["id"], s["customer"], s["status"], (s.get("currency") or "usd").lower(),
             s["start_date"], s.get("trial_end"), s.get("ended_at"), amount,
             len(s["items"]["data"]), unpriced, 1 if s.get("discounts") else 0),
        )

    for c in bronze.get("charges", []):
        currency = c["currency"].lower()
        email = ((c.get("billing_details") or {}).get("email") or "").lower() or None
        captured = c.get("amount_captured")
        if captured is None:
            captured = c["amount"] if c.get("captured") else 0
        db.execute(
            "INSERT OR IGNORE INTO charges VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (c["id"], c.get("customer"), email, to_major(c["amount"], currency),
             to_major(captured, currency), to_major(c.get("amount_refunded") or 0, currency),
             currency, c["status"], 1 if c.get("captured") else 0,
             1 if c.get("disputed") else 0, c["created"]),
        )

    for r in bronze.get("refunds", []):
        currency = r["currency"].lower()
        db.execute(
            "INSERT OR IGNORE INTO refunds VALUES (?, ?, ?, ?, ?, ?)",
            (r["id"], r.get("charge"), to_major(r["amount"], currency), currency,
             r["status"], r["created"]),
        )

    load_shopify(db, bronze)
    db.commit()


def to_unix(text):
    if not text:
        return None
    return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())


def shop_amount(bag):
    amount = float(bag["shopMoney"]["amount"])
    if not math.isfinite(amount):
        raise ValueError(f"amount is not a real number: {bag['shopMoney']['amount']}")
    return amount


def load_shopify(db, bronze):
    for handle in bronze.get("shopify_scopes", []):
        db.execute("INSERT OR IGNORE INTO shop_scopes VALUES (?)", (handle,))

    for o in bronze.get("shopify_orders", []):
        customer = (o.get("customer") or {}).get("id")
        db.execute(
            "INSERT OR IGNORE INTO shop_orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (o["id"], o["name"], to_unix(o["createdAt"]), to_unix(o["processedAt"]),
             to_unix(o.get("cancelledAt")), 1 if o["test"] else 0, o.get("displayFinancialStatus"),
             o["currencyCode"].lower(), customer, shop_amount(o["totalPriceSet"]),
             shop_amount(o["totalReceivedSet"]), shop_amount(o["totalRefundedSet"]),
             shop_amount(o["netPaymentSet"])),
        )
        for r in o.get("refunds") or []:
            db.execute(
                "INSERT OR IGNORE INTO shop_refunds VALUES (?, ?, ?, ?, ?)",
                (r["id"], o["id"], to_unix(r["processedAt"]), shop_amount(r["totalRefundedSet"]),
                 r["totalRefundedSet"]["shopMoney"]["currencyCode"].lower()),
            )


def connect(path):
    return sqlite3.connect(path)
