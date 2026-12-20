from collections import defaultdict
from datetime import datetime, timezone

import pytest

from metrics_check import checks, gold, sample_data, shopify_source, silver

# shopify numbers counted by hand first, then a plain python second opinion on the sample data


def iso(year, month, day):
    return datetime(year, month, day, 12, tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def bag(amount):
    return {"shopMoney": {"amount": str(amount), "currencyCode": "PLN"}}


def order(n, total, processed, received=None, status="PAID", test=False, created=None, refunds=()):
    if received is None:
        received = total
    refunded = sum(a for a, _ in refunds)
    return {
        "id": f"gid://shopify/Order/{n}", "name": f"#{n}",
        "createdAt": created or processed, "processedAt": processed, "cancelledAt": None,
        "test": test, "displayFinancialStatus": status, "currencyCode": "PLN",
        "customer": {"id": "gid://shopify/Customer/1"},
        "totalPriceSet": bag(total), "totalReceivedSet": bag(received),
        "totalRefundedSet": bag(refunded), "netPaymentSet": bag(round(received - refunded, 2)),
        "refunds": [{"id": f"gid://shopify/Refund/{n}{i}", "createdAt": when, "processedAt": when,
                     "totalRefundedSet": bag(a)} for i, (a, when) in enumerate(refunds)],
    }


def hand_bronze(scopes=("read_orders",)):
    return {
        "shopify_scopes": list(scopes),
        "shopify_orders": [
            order(1, 100.00, iso(2026, 10, 5)),
            order(2, 50.50, iso(2026, 10, 6), test=True, status="PARTIALLY_REFUNDED",
                  refunds=[(10.00, iso(2026, 11, 4))]),
            order(3, 80.00, iso(2026, 10, 7), received=0, status="PENDING"),
            order(4, 300.00, iso(2026, 10, 8), received=120.00, status="PARTIALLY_PAID"),
            order(5, 200.00, iso(2026, 10, 10), status="PARTIALLY_REFUNDED",
                  refunds=[(60.00, iso(2026, 11, 3))]),
            order(6, 40.00, iso(2026, 11, 15), created=iso(2026, 12, 1)),
        ],
    }


def build_db(bronze):
    db = silver.connect(":memory:")
    silver.load(db, bronze)
    gold.build(db)
    return db


def sales(db, month):
    return db.execute(
        "SELECT gross, refunded, net, orders, aov FROM shop_monthly_sales WHERE month = ?", (month,)
    ).fetchone()


def test_october_counts_only_money_received_on_real_orders():
    assert sales(build_db(hand_bronze()), "2026-10") == (420.0, 0.0, 420.0, 3, 140.0)


def test_refund_and_backdated_order_land_in_november():
    assert sales(build_db(hand_bronze()), "2026-11") == (40.0, 60.0, -20.0, 1, 40.0)


def test_shopify_checks_on_hand_data():
    bronze = hand_bronze()
    found = {r["check"]: r for r in checks.run_all(build_db(bronze), bronze)}
    assert found["shop_refund_mismatch"]["rows"] == 0
    assert found["shop_net_mismatch"]["rows"] == 0
    assert found["shop_test_orders"]["rows"] == 1
    assert found["shop_not_paid"]["rows"] == 1
    assert found["shop_backdated"]["rows"] == 1
    assert found["shop_history_window"]["rows"] == 1


def test_history_window_is_fine_with_read_all_orders():
    bronze = hand_bronze(scopes=("read_orders", "read_all_orders"))
    found = {r["check"]: r for r in checks.run_all(build_db(bronze), bronze)}
    assert found["shop_history_window"]["rows"] == 0


def test_shopify_only_run_has_no_stripe_checks():
    bronze = hand_bronze()
    names = [r["check"] for r in checks.run_all(build_db(bronze), bronze)]
    assert names[0] == "duplicate_ids"
    assert all(n == "duplicate_ids" or n.startswith("shop_") for n in names)


def test_stripe_only_run_has_no_shopify_checks():
    bronze = {"customers": [], "subscriptions": [], "charges": [], "refunds": []}
    names = [r["check"] for r in checks.run_all(build_db(bronze), bronze)]
    assert not any(n.startswith("shop_") for n in names)


def month_of(text):
    return text[:7]


def test_sample_shop_sales_same_as_plain_python():
    orders = sample_data.build()["shopify_orders"]
    expected = defaultdict(lambda: [0.0, 0.0, 0])
    for o in orders:
        if o["test"]:
            continue
        if o["displayFinancialStatus"] in ("PAID", "PARTIALLY_PAID", "PARTIALLY_REFUNDED", "REFUNDED"):
            key = month_of(o["processedAt"])
            expected[key][0] += float(o["totalReceivedSet"]["shopMoney"]["amount"])
            expected[key][2] += 1
        for r in o["refunds"]:
            expected[month_of(r["processedAt"])][1] += float(r["totalRefundedSet"]["shopMoney"]["amount"])

    db = build_db(sample_data.build())
    rows = db.execute("SELECT month, gross, refunded, net, orders FROM shop_monthly_sales").fetchall()
    assert len(rows) == len(expected)
    for month, gross, refunded, net, count in rows:
        want = expected[month]
        assert gross == pytest.approx(want[0], abs=0.01)
        assert refunded == pytest.approx(want[1], abs=0.01)
        assert net == pytest.approx(want[0] - want[1], abs=0.01)
        assert count == want[2]


def test_orders_paging_follows_the_cursor(monkeypatch):
    pages = {
        None: {"orders": {"nodes": [{"id": "a"}, {"id": "b"}],
                          "pageInfo": {"hasNextPage": True, "endCursor": "c1"}}},
        "c1": {"orders": {"nodes": [{"id": "c"}], "pageInfo": {"hasNextPage": False, "endCursor": None}}},
    }
    seen = []

    def fake_query(shop, token, query, variables=None):
        seen.append(variables["cursor"])
        return pages[variables["cursor"]]

    monkeypatch.setattr(shopify_source, "run_query", fake_query)
    rows = shopify_source.fetch_orders("shop", "token")
    assert [r["id"] for r in rows] == ["a", "b", "c"]
    assert seen == [None, "c1"]


def test_settings_are_cleaned(monkeypatch):
    monkeypatch.setenv("SHOPIFY_SHOP", ' "my-store.myshopify.com" ')
    monkeypatch.setenv("SHOPIFY_CLIENT_ID", " abc")
    monkeypatch.setenv("SHOPIFY_CLIENT_SECRET", "xyz ")
    assert shopify_source.get_settings() == ("my-store", "abc", "xyz")


def test_missing_settings_stop_the_run(monkeypatch):
    monkeypatch.delenv("SHOPIFY_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("SHOPIFY_SHOP", "my-store")
    monkeypatch.setenv("SHOPIFY_CLIENT_ID", "abc")
    with pytest.raises(SystemExit):
        shopify_source.get_settings()
