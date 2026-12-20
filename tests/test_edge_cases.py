import io
import json
import urllib.error

import pytest

import run
from metrics_check import checks, gold, sample_data, shopify_source, silver, stripe_source

# things that would break or lie in real use, each one found while checking the project


def test_currency_units():
    assert silver.to_major(1099, "usd") == 10.99
    assert silver.to_major(500, "jpy") == 500.0
    assert silver.to_major(500, "ugx") == 5.0
    assert silver.to_major(500, "isk") == 5.0
    assert silver.to_major(500, "JPY") == 500.0


def sub_with_items(has_more):
    return {
        "id": "sub_1", "customer": "cus_1", "status": "active", "currency": "usd",
        "start_date": 1, "trial_end": None, "ended_at": None, "discounts": [],
        "items": {"has_more": has_more, "data": [{"quantity": 1, "price": {
            "unit_amount": 1000, "recurring": {"interval": "month", "interval_count": 1}}}]},
    }


def run_checks(bronze):
    db = silver.connect(":memory:")
    silver.load(db, bronze)
    gold.build(db)
    return {r["check"]: r for r in checks.run_all(db, bronze)}


def stripe_bronze(**changes):
    bronze = {"customers": [], "subscriptions": [], "charges": [], "refunds": []}
    bronze.update(changes)
    return bronze


def test_cut_off_item_list_is_flagged():
    found = run_checks(stripe_bronze(subscriptions=[sub_with_items(True)]))
    assert found["missing_price"]["rows"] == 1
    found = run_checks(stripe_bronze(subscriptions=[sub_with_items(False)]))
    assert found["missing_price"]["rows"] == 0


def test_three_decimal_currency_is_warned():
    charge = {"id": "ch_1", "customer": None, "billing_details": {}, "amount": 5000,
              "amount_captured": 5000, "amount_refunded": 0, "currency": "kwd",
              "status": "succeeded", "captured": True, "disputed": False, "created": 1}
    found = run_checks(stripe_bronze(charges=[charge]))
    assert found["unsure_decimals"]["rows"] == 1


def test_empty_accounts_do_not_crash(tmp_path, monkeypatch):
    empty = stripe_bronze(shopify_orders=[], shopify_scopes=["read_orders"])
    monkeypatch.setattr(sample_data, "build", lambda: empty)
    results = run.run_pipeline("sample", tmp_path)
    assert all(r["status"] in ("pass", "warn") for r in results)
    assert json.loads((tmp_path / "golden.json").read_text(encoding="utf-8")) == []
    assert (tmp_path / "report.md").exists()


@pytest.mark.parametrize("shop", ["evil.com/x?", "a.b", "my store", "../x", "https://x"])
def test_shop_name_cannot_point_somewhere_else(monkeypatch, shop):
    monkeypatch.setenv("SHOPIFY_SHOP", shop)
    monkeypatch.setenv("SHOPIFY_CLIENT_ID", "abc")
    monkeypatch.setenv("SHOPIFY_CLIENT_SECRET", "xyz")
    with pytest.raises(SystemExit):
        shopify_source.get_settings()


def test_shop_name_in_capitals_is_fine(monkeypatch):
    monkeypatch.setenv("SHOPIFY_SHOP", "My-Store.myshopify.com")
    monkeypatch.setenv("SHOPIFY_CLIENT_ID", "abc")
    monkeypatch.setenv("SHOPIFY_CLIENT_SECRET", "xyz")
    assert shopify_source.get_settings()[0] == "my-store"


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def flaky_urlopen(failures, body):
    calls = []

    def fake(request, timeout=30):
        calls.append(request.full_url)
        if len(calls) <= len(failures):
            error = failures[len(calls) - 1]
            if isinstance(error, int):
                raise urllib.error.HTTPError(request.full_url, error, "err", {}, io.BytesIO(b"{}"))
            raise error
        return FakeResponse(json.dumps(body).encode("utf-8"))

    return fake, calls


def test_stripe_retries_server_errors_and_network_drops(monkeypatch):
    fake, calls = flaky_urlopen([503, urllib.error.URLError("reset")], {"data": [], "has_more": False})
    monkeypatch.setattr(stripe_source.urllib.request, "urlopen", fake)
    monkeypatch.setattr(stripe_source.time, "sleep", lambda s: None)
    assert stripe_source.fetch_page("sk_test_x", "charges", {}) == {"data": [], "has_more": False}
    assert len(calls) == 3


def test_stripe_does_not_retry_a_bad_key(monkeypatch):
    fake, calls = flaky_urlopen([401], {})
    monkeypatch.setattr(stripe_source.urllib.request, "urlopen", fake)
    monkeypatch.setattr(stripe_source.time, "sleep", lambda s: None)
    with pytest.raises(urllib.error.HTTPError):
        stripe_source.fetch_page("sk_test_x", "charges", {})
    assert len(calls) == 1


def test_shopify_retries_server_errors(monkeypatch):
    fake, calls = flaky_urlopen([502], {"data": {"ok": True}})
    monkeypatch.setattr(shopify_source.urllib.request, "urlopen", fake)
    monkeypatch.setattr(shopify_source.time, "sleep", lambda s: None)
    assert shopify_source.graphql("shop", "token", "{ ok }") == {"data": {"ok": True}}
    assert len(calls) == 2


def test_shopify_waits_when_throttled(monkeypatch):
    replies = [{"errors": [{"message": "Throttled", "extensions": {"code": "THROTTLED"}}]},
               {"data": {"ok": True}}]
    monkeypatch.setattr(shopify_source.urllib.request, "urlopen",
                        lambda request, timeout=30: FakeResponse(json.dumps(replies.pop(0)).encode("utf-8")))
    monkeypatch.setattr(shopify_source.time, "sleep", lambda s: None)
    assert shopify_source.graphql("shop", "token", "{ ok }") == {"data": {"ok": True}}


def test_secret_is_not_in_the_error_message(monkeypatch):
    def fake(request, timeout=30):
        raise urllib.error.HTTPError(request.full_url, 400, "bad", {}, io.BytesIO(b"application_cannot_be_found"))

    monkeypatch.setattr(shopify_source.urllib.request, "urlopen", fake)
    with pytest.raises(SystemExit) as stop:
        shopify_source.get_token("my-store", "client-id", "very-secret-value")
    assert "very-secret-value" not in str(stop.value)
    assert "application_cannot_be_found" in str(stop.value)


def test_stripe_key_with_spaces_is_cleaned(monkeypatch):
    monkeypatch.setenv("STRIPE_API_KEY", ' "sk_test_abc" ')
    assert stripe_source.get_key() == "sk_test_abc"


def test_bad_answer_files_stop_with_a_message(tmp_path):
    (tmp_path / "golden.json").write_text("[]", encoding="utf-8")
    with pytest.raises(SystemExit):
        run.score_answers(tmp_path, tmp_path / "missing.json")
    (tmp_path / "a.json").write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(SystemExit):
        run.score_answers(tmp_path, tmp_path / "a.json")
    (tmp_path / "b.json").write_text("not json", encoding="utf-8")
    with pytest.raises(SystemExit):
        run.score_answers(tmp_path, tmp_path / "b.json")


def test_score_before_any_run_stops_with_a_message(tmp_path):
    (tmp_path / "a.json").write_text('{"q1": 1}', encoding="utf-8")
    with pytest.raises(SystemExit) as stop:
        run.score_answers(tmp_path, tmp_path / "a.json")
    assert "run the pipeline first" in str(stop.value)


def test_stripe_api_version_is_pinned(monkeypatch):
    seen = []

    def fake(request, timeout=30):
        seen.append(request.get_header("Stripe-version"))
        return FakeResponse(b'{"data": [], "has_more": false}')

    monkeypatch.setattr(stripe_source.urllib.request, "urlopen", fake)
    stripe_source.fetch_page("sk_test_x", "charges", {})
    assert seen == [stripe_source.STRIPE_VERSION]


def priced_sub(amount, interval, count=1, quantity=1, usage="licensed"):
    return {"items": {"data": [{"quantity": quantity, "price": {
        "unit_amount": amount, "recurring": {"interval": interval, "interval_count": count, "usage_type": usage}}}]},
        "currency": "usd"}


@pytest.mark.parametrize("amount, interval, count, monthly", [
    (3000, "month", 1, 30.0),
    (9000, "month", 3, 30.0),
    (36000, "year", 1, 30.0),
    (72000, "year", 2, 30.0),
    (1000, "week", 1, 1000 / 100 * 52 / 12),
    (100, "day", 1, 365 / 12),
])
def test_every_billing_interval_becomes_a_monthly_amount(amount, interval, count, monthly):
    total, unpriced = silver.monthly_amount(priced_sub(amount, interval, count))
    assert unpriced == 0
    assert total == pytest.approx(monthly, abs=0.001)


def test_quantity_zero_is_kept_as_zero():
    total, _ = silver.monthly_amount(priced_sub(3000, "month", quantity=0))
    assert total == 0


def test_metered_price_is_not_guessed():
    total, unpriced = silver.monthly_amount(priced_sub(3000, "month", usage="metered"))
    assert total == 0
    assert unpriced == 1


@pytest.mark.parametrize("month, start, end", [
    ("2026-12", "2026-12-01 00:00:00", "2027-01-01 00:00:00"),
    ("2028-02", "2028-02-01 00:00:00", "2028-03-01 00:00:00"),
    ("2027-02", "2027-02-01 00:00:00", "2027-03-01 00:00:00"),
])
def test_month_edges(month, start, end):
    from datetime import datetime, timezone
    first, last = gold.month_bounds(month)

    def stamp(text):
        return int(datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp())

    assert first == stamp(start) - 1
    assert last == stamp(end) - 1


def test_charge_at_the_first_second_of_a_month_belongs_to_that_month():
    from datetime import datetime, timezone
    stamp = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp())
    charge = {"id": "ch_1", "customer": "cus_1", "billing_details": {}, "amount": 1000,
              "amount_captured": 1000, "amount_refunded": 0, "currency": "usd",
              "status": "succeeded", "captured": True, "disputed": False, "created": stamp}
    db = silver.connect(":memory:")
    silver.load(db, stripe_bronze(charges=[charge]))
    gold.build(db)
    assert db.execute("SELECT month FROM monthly_revenue").fetchall() == [("2027-01",)]


def test_refund_without_a_charge_is_a_warning_not_a_failure():
    refund = {"id": "re_1", "charge": None, "amount": 500, "currency": "usd",
              "status": "succeeded", "created": 1}
    found = run_checks(stripe_bronze(refunds=[refund]))
    assert found["orphan_refunds"]["rows"] == 0
    assert found["refunds_without_charge"]["rows"] == 1


def shop_order(cancelled, received, refunded):
    def bag(x):
        return {"shopMoney": {"amount": str(x), "currencyCode": "PLN"}}
    return {"id": "gid://shopify/Order/1", "name": "#1", "createdAt": "2026-10-01T10:00:00Z",
            "processedAt": "2026-10-01T10:00:00Z", "cancelledAt": cancelled, "test": False,
            "displayFinancialStatus": "PAID", "currencyCode": "PLN", "totalPriceSet": bag(received),
            "totalReceivedSet": bag(received), "totalRefundedSet": bag(refunded),
            "netPaymentSet": bag(received - refunded),
            "refunds": [{"id": "r1", "createdAt": "2026-10-02T10:00:00Z", "processedAt": "2026-10-02T10:00:00Z",
                         "totalRefundedSet": bag(refunded)}] if refunded else []}


def test_cancelled_order_that_kept_money_is_warned():
    found = run_checks({"shopify_orders": [shop_order("2026-10-03T10:00:00Z", 100, 40)], "shopify_scopes": []})
    assert found["shop_cancelled"]["rows"] == 1


def test_cancelled_and_fully_refunded_order_is_fine():
    found = run_checks({"shopify_orders": [shop_order("2026-10-03T10:00:00Z", 100, 100)], "shopify_scopes": []})
    assert found["shop_cancelled"]["rows"] == 0


@pytest.mark.parametrize("text, number", [
    ("1,234.50 USD", 1234.5),
    ("$1,234.50", 1234.5),
    ("-12.5%", -12.5),
    ("about 33 orders", 33.0),
    (33, 33.0),
    ("in 2026-12 it was 500", None),
    ("no idea", None),
    (None, None),
    (True, None),
])
def test_reading_numbers_out_of_answers(text, number):
    from metrics_check import ai_eval
    assert ai_eval.to_number(text) == number


def test_two_customers_with_the_same_email_do_not_double_count_guests():
    customers = [{"id": "cus_1", "email": "same@example.com", "created": 1},
                 {"id": "cus_2", "email": "SAME@example.com", "created": 2}]
    charge = {"id": "ch_1", "customer": None, "billing_details": {"email": "same@example.com"},
              "amount": 1000, "amount_captured": 1000, "amount_refunded": 0, "currency": "usd",
              "status": "succeeded", "captured": True, "disputed": False, "created": 1}
    found = run_checks(stripe_bronze(customers=customers, charges=[charge]))
    assert found["guest_charges"]["rows"] == 1
    assert found["guest_charges"]["detail"] == "1 of 1 can be linked to a customer by email"
