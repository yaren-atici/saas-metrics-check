import json
import time
from collections import defaultdict
from datetime import datetime, timezone

import pytest

from metrics_check import sample_data, silver
from run import run_pipeline

# second way of getting the same numbers in plain python, if sql and this disagree something is wrong


@pytest.fixture
def run(tmp_path):
    results = run_pipeline("sample", tmp_path)
    db = silver.connect(tmp_path / "metrics.db")
    yield {r["check"]: r for r in results}, db, tmp_path
    db.close()


def month_of(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m")


def major(amount, currency):
    return float(amount) if currency == "jpy" else amount / 100


def first_copy(rows):
    seen = {}
    for r in rows:
        seen.setdefault(r["id"], r)
    return list(seen.values())


def test_every_planted_problem_is_found(run):
    results, _, _ = run
    for name, expected in sample_data.PLANTED.items():
        assert results[name]["status"] == "fail"
        assert results[name]["rows"] == expected
    assert results["negative_amounts"]["status"] == "pass"


def test_edge_cases_are_warned(run):
    results, _, _ = run
    assert results["not_fully_captured"]["rows"] == 2
    assert results["disputed_charges"]["rows"] == 1
    assert results["discounted_subscriptions"]["rows"] == 1
    assert results["not_collecting"]["rows"] == 1
    assert results["mixed_currency"]["status"] == "warn"


def test_revenue_same_as_plain_python(run):
    _, db, _ = run
    bronze = sample_data.build()
    expected = defaultdict(lambda: [0.0, 0.0, 0])
    for c in first_copy(bronze["charges"]):
        if c["status"] == "succeeded" and c["captured"]:
            key = (month_of(c["created"]), c["currency"])
            expected[key][0] += major(c["amount_captured"], c["currency"])
            expected[key][2] += 1
    for r in bronze["refunds"]:
        if r["status"] == "succeeded":
            key = (month_of(r["created"]), r["currency"])
            expected[key][1] += major(r["amount"], r["currency"])

    rows = db.execute("SELECT month, currency, gross, refunded, net, orders FROM monthly_revenue").fetchall()
    assert len(rows) == len(expected)
    for month, currency, gross, refunded, net, orders in rows:
        want = expected[(month, currency)]
        assert gross == pytest.approx(want[0], abs=0.01)
        assert refunded == pytest.approx(want[1], abs=0.01)
        assert net == pytest.approx(want[0] - want[1], abs=0.01)
        assert orders == want[2]


def plain_monthly(sub):
    if not sub["items"]["data"]:
        return None
    total = 0
    for item in sub["items"]["data"]:
        price = item["price"]
        per_month = price["unit_amount"] * item["quantity"] / 100
        if price["recurring"]["interval"] == "year":
            per_month = per_month / 12
        total += per_month
    return total


def paying_at(sub, moment):
    if plain_monthly(sub) is None or sub["status"] in ("incomplete", "incomplete_expired"):
        return False
    if sub["start_date"] > moment:
        return False
    if sub["ended_at"] is not None and sub["ended_at"] <= moment:
        return False
    if sub["trial_end"] is not None and sub["trial_end"] > moment:
        return False
    return True


def test_mrr_same_as_plain_python(run):
    _, db, _ = run
    subs = sample_data.build()["subscriptions"]
    rows = db.execute(
        "SELECT month, active_start, active_end, mrr, churned, churn_rate FROM monthly_subscriptions"
    ).fetchall()
    assert rows
    for month, active_start, active_end, mrr, churned, churn_rate in rows:
        year, mon = int(month[:4]), int(month[5:])
        if mon == 12:
            nxt = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
        else:
            nxt = datetime(year, mon + 1, 1, tzinfo=timezone.utc)
        now = int(time.time())
        start = min(int(datetime(year, mon, 1, tzinfo=timezone.utc).timestamp()) - 1, now)
        end = min(int(nxt.timestamp()) - 1, now)
        paying = [s for s in subs if paying_at(s, end)]
        paying_before = [s for s in subs if paying_at(s, start)]
        left = [s for s in subs if s["ended_at"] and start < s["ended_at"] <= end
                and paying_at(s, s["ended_at"] - 1)]
        assert active_end == len(paying)
        assert active_start == len(paying_before)
        assert mrr == pytest.approx(sum(plain_monthly(s) for s in paying), abs=0.01)
        assert churned == len(left)
        if paying_before:
            assert churn_rate == pytest.approx(len(left) / len(paying_before), abs=0.0001)
        else:
            assert churn_rate is None


def test_history_keeps_every_run(run):
    _, db, folder = run
    run_pipeline("sample", folder)
    db2 = silver.connect(folder / "metrics.db")
    runs = db2.execute("SELECT COUNT(DISTINCT run_at), COUNT(*) FROM dq_history").fetchone()
    checks = db2.execute("SELECT COUNT(DISTINCT check_name) FROM dq_history").fetchone()[0]
    db2.close()
    assert runs[1] == checks * 2


def test_golden_answers_come_from_gold(run):
    _, db, folder = run
    golden = json.loads((folder / "golden.json").read_text(encoding="utf-8"))
    by_id = {q["id"]: q["answer"] for q in golden}
    net = db.execute(
        "SELECT net FROM monthly_revenue WHERE month = '2026-12' AND currency = 'usd'"
    ).fetchone()[0]
    assert by_id["q3"] == net
    public = json.loads((folder / "questions.json").read_text(encoding="utf-8"))
    assert all("answer" not in q for q in public)
