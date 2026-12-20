from datetime import datetime, timezone

import pytest

from metrics_check import ai_eval, checks, gold, silver

# every expected number here was worked out by hand on paper first


def ts(year, month, day):
    return int(datetime(year, month, day, 12, tzinfo=timezone.utc).timestamp())


def sub(sub_id, amount, interval, start, status="active", quantity=1, trial_end=None, ended_at=None):
    return {
        "id": sub_id, "customer": "cus_1", "status": status, "currency": "usd",
        "start_date": start, "trial_end": trial_end, "ended_at": ended_at, "discounts": [],
        "items": {"data": [{"quantity": quantity, "price": {
            "unit_amount": amount, "recurring": {"interval": interval, "interval_count": 1}}}]},
    }


def charge(charge_id, amount, created, captured=True, amount_captured=None, status="succeeded",
           currency="usd", refunded=0):
    if amount_captured is None:
        amount_captured = amount if captured else 0
    return {
        "id": charge_id, "customer": "cus_1", "billing_details": {"email": "a@example.com"},
        "amount": amount, "amount_captured": amount_captured, "amount_refunded": refunded,
        "currency": currency, "status": status, "captured": captured,
        "disputed": False, "created": created,
    }


def hand_bronze():
    return {
        "customers": [{"id": "cus_1", "email": "a@example.com", "created": ts(2026, 1, 1)}],
        "subscriptions": [
            sub("sub_year", 120000, "year", ts(2026, 1, 5)),
            sub("sub_two_seats", 2900, "month", ts(2026, 1, 10), quantity=2),
            sub("sub_trial", 4900, "month", ts(2026, 1, 20), status="active", trial_end=ts(2026, 2, 15)),
            sub("sub_left", 1000, "month", ts(2026, 1, 3), status="canceled", ended_at=ts(2026, 2, 10)),
            sub("sub_never_paid", 9900, "month", ts(2026, 1, 7), status="incomplete_expired",
                ended_at=ts(2026, 1, 8)),
            sub("sub_metered", None, "month", ts(2026, 1, 2)),
            sub("sub_quit_in_trial", 4900, "month", ts(2026, 1, 25), status="canceled",
                trial_end=ts(2026, 2, 25), ended_at=ts(2026, 2, 12)),
            sub("sub_waiting", 9900, "month", ts(2026, 1, 31), status="incomplete"),
            sub("sub_gave_up", 9900, "month", ts(2026, 2, 1), status="incomplete_expired",
                ended_at=ts(2026, 2, 2)),
        ],
        "charges": [
            charge("ch_full", 10000, ts(2026, 1, 4), refunded=2500),
            charge("ch_hold", 5000, ts(2026, 1, 6), captured=False),
            charge("ch_part", 8000, ts(2026, 1, 9), amount_captured=3000),
            charge("ch_failed", 2000, ts(2026, 1, 12), captured=False, status="failed"),
            charge("ch_yen", 500, ts(2026, 1, 15), currency="jpy"),
        ],
        "refunds": [
            {"id": "re_1", "charge": "ch_full", "amount": 2500, "currency": "usd",
             "status": "succeeded", "created": ts(2026, 2, 3)},
            {"id": "re_2", "charge": "ch_full", "amount": 1000, "currency": "usd",
             "status": "failed", "created": ts(2026, 2, 4)},
        ],
    }


@pytest.fixture
def db():
    conn = silver.connect(":memory:")
    silver.load(conn, hand_bronze())
    gold.build(conn)
    yield conn
    conn.close()


@pytest.fixture
def found(db):
    return {r["check"]: r for r in checks.run_all(db, hand_bronze())}


def revenue(db, month, currency):
    return db.execute(
        "SELECT gross, refunded, net, orders, aov FROM monthly_revenue WHERE month = ? AND currency = ?",
        (month, currency),
    ).fetchone()


def subs(db, month):
    return db.execute(
        "SELECT active_start, active_end, mrr, churned, churn_rate FROM monthly_subscriptions WHERE month = ?",
        (month,),
    ).fetchone()


def test_january_revenue_counts_only_captured_money(db):
    assert revenue(db, "2026-01", "usd") == (130.0, 0.0, 130.0, 2, 65.0)


def test_refund_lands_in_the_month_it_happened(db):
    assert revenue(db, "2026-02", "usd") == (0.0, 25.0, -25.0, 0, None)


def test_yen_has_no_decimals(db):
    assert revenue(db, "2026-01", "jpy") == (500.0, 0.0, 500.0, 1, 500.0)


def test_january_subscriptions(db):
    assert subs(db, "2026-01") == (0, 4, 168.0, 0, None)


def test_february_trial_starts_paying_and_one_leaves(db):
    assert subs(db, "2026-02") == (4, 4, 207.0, 1, 0.25)


def test_failed_refund_does_not_count_against_the_charge(found):
    assert found["refund_mismatch"]["status"] == "pass"


def test_price_we_cannot_read_is_flagged(found):
    assert found["missing_price"]["rows"] == 1
    assert found["missing_price"]["detail"] == "sub_metered"


def test_one_month_of_sales_still_gives_questions(db):
    questions = ai_eval.build_questions(db)
    by_id = {q["id"]: q["answer"] for q in questions}
    assert len(questions) == 8
    assert "q9" not in by_id
    assert by_id["q3"] == 130.0
    assert by_id["q6"] == 168.0


def test_month_in_progress_only_counts_up_to_now():
    conn = silver.connect(":memory:")
    silver.load(conn, hand_bronze())
    gold.build(conn, now=ts(2026, 2, 12))
    row = conn.execute(
        "SELECT active_start, active_end, mrr, churned FROM monthly_subscriptions WHERE month = '2026-02'"
    ).fetchone()
    conn.close()
    assert row == (4, 3, 158.0, 1)
