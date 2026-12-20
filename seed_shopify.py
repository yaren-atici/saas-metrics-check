import time
import uuid

from metrics_check.shopify_source import get_settings, get_token, run_query

# dev stores allow five new orders a minute, so this waits between orders

ORDERS = [
    {"tag": "seed-01", "title": "Notebook", "price": "49.99", "qty": 2, "processed": "2026-10-05T10:00:00Z"},
    {"tag": "seed-02", "title": "Desk lamp", "price": "250.00", "qty": 1, "processed": "2026-10-12T10:00:00Z",
     "refund": ("250.00", "2026-10-20T10:00:00Z")},
    {"tag": "seed-03", "title": "Pen set", "price": "20.00", "qty": 3, "processed": "2026-10-25T10:00:00Z",
     "refund": ("15.00", "2026-11-02T10:00:00Z")},
    {"tag": "seed-04", "title": "Backpack", "price": "149.90", "qty": 1, "processed": "2026-11-08T10:00:00Z"},
    {"tag": "seed-05", "title": "Chair", "price": "80.00", "qty": 1, "processed": "2026-11-15T10:00:00Z",
     "pending": True},
    {"tag": "seed-06", "title": "Monitor", "price": "500.00", "qty": 1, "processed": "2026-11-20T10:00:00Z",
     "test": True},
    {"tag": "seed-07", "title": "Stickers", "price": "12.50", "qty": 4, "processed": "2026-12-03T10:00:00Z"},
    {"tag": "seed-08", "title": "Keyboard", "price": "320.00", "qty": 1, "processed": "2026-12-10T10:00:00Z",
     "refund": ("20.00", "2026-12-15T10:00:00Z")},
    {"tag": "seed-09", "title": "Mouse pad", "price": "75.25", "qty": 1, "processed": "2026-12-18T10:00:00Z"},
]

EXPECTED = [
    "2026-10 pln: gross 409.98, refunded 250.00, net 159.98, orders 3, aov 136.66",
    "2026-11 pln: gross 149.90, refunded 15.00, net 134.90, orders 1, aov 149.90",
    "2026-12 pln: gross 445.25, refunded 20.00, net 425.25, orders 3, aov 148.42",
    "checks: no fails, shop_test_orders 1, shop_not_paid 1, shop_backdated 6, shop_history_window 1",
]

CREATE = """
mutation Create($order: OrderCreateOrderInput!, $options: OrderCreateOptionsInput) {
  orderCreate(order: $order, options: $options) {
    order { id name transactions { id kind status } }
    userErrors { field message }
  }
}
"""

REFUND = """
mutation Refund($input: RefundInput!) {
  refundCreate(input: $input) @idempotent(key: "KEY") {
    refund { id }
    userErrors { field message }
  }
}
"""

EXISTING = """
{ orders(first: 50, query: "tag:seed") {
    nodes { id name tags refunds { id } transactions { id kind status } } } }
"""


def check_store(shop, token):
    data = run_query(shop, token, "{ shop { plan { partnerDevelopment } } }")
    if not data["shop"]["plan"]["partnerDevelopment"]:
        raise SystemExit("this is not a development store, stopping")
    other = run_query(shop, token, '{ orders(first: 1, query: "-tag:seed") { nodes { id } } }')
    if other["orders"]["nodes"]:
        raise SystemExit("this store has orders this script did not make, the totals would not be known")


def stop_on_errors(data, name):
    errors = data[name]["userErrors"]
    if errors:
        raise SystemExit(f"{name} failed: {errors}")


def create_order(shop, token, spec):
    amount = f"{float(spec['price']) * spec['qty']:.2f}"
    order = {
        "processedAt": spec["processed"],
        "currency": "PLN",
        "test": spec.get("test", False),
        "tags": ["seed", spec["tag"]],
        "lineItems": [{
            "title": spec["title"],
            "quantity": spec["qty"],
            "priceSet": {"shopMoney": {"amount": spec["price"], "currencyCode": "PLN"}},
        }],
    }
    if spec.get("pending"):
        order["financialStatus"] = "PENDING"
    else:
        order["transactions"] = [{
            "kind": "SALE",
            "status": "SUCCESS",
            "gateway": "manual",
            "test": spec.get("test", False),
            "processedAt": spec["processed"],
            "amountSet": {"shopMoney": {"amount": amount, "currencyCode": "PLN"}},
        }]
    options = {"sendReceipt": False, "sendFulfillmentReceipt": False}
    data = run_query(shop, token, CREATE, {"order": order, "options": options})
    stop_on_errors(data, "orderCreate")
    created = data["orderCreate"]["order"]
    print(f"order {created['name']} {spec['tag']} {amount} pln")
    return created


def refund_order(shop, token, order, spec):
    amount, when = spec["refund"]
    sale = [t for t in order["transactions"] if t["kind"] == "SALE" and t["status"] == "SUCCESS"]
    refund = {
        "orderId": order["id"],
        "processedAt": when,
        "notify": False,
        "transactions": [{
            "orderId": order["id"],
            "parentId": sale[0]["id"],
            "amount": amount,
            "gateway": "manual",
            "kind": "REFUND",
        }],
    }
    for attempt in range(6):
        data = run_query(shop, token, REFUND.replace("KEY", str(uuid.uuid4())), {"input": refund})
        busy = any("temporarily unavailable" in e["message"] for e in data["refundCreate"]["userErrors"])
        if not busy:
            break
        print(f"{order['name']} is still being processed, trying the refund again in 5 seconds")
        time.sleep(5)
    stop_on_errors(data, "refundCreate")
    print(f"refund {amount} pln on {order['name']}")


def main():
    shop, client_id, secret = get_settings()
    token = get_token(shop, client_id, secret)
    check_store(shop, token)

    existing = {}
    for node in run_query(shop, token, EXISTING)["orders"]["nodes"]:
        for tag in node["tags"]:
            if tag.startswith("seed-"):
                existing[tag] = node

    made_one = False
    for spec in ORDERS:
        order = existing.get(spec["tag"])
        if order is None:
            if made_one:
                time.sleep(13)
            order = create_order(shop, token, spec)
            made_one = True
        else:
            print(f"{spec['tag']} already there as {order['name']}")
        if spec.get("refund") and not order.get("refunds"):
            refund_order(shop, token, order, spec)

    print()
    print("what the report should show:")
    for line in EXPECTED:
        print("  " + line)


if __name__ == "__main__":
    main()
