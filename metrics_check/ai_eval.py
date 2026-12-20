import json
import re

# the right answers come from the gold tables, so any ai summary can be checked against them

MONEY_TOLERANCE = 0.005


def latest_months(db, currency):
    rows = db.execute(
        "SELECT month FROM monthly_revenue WHERE currency = ? AND orders > 0 ORDER BY month",
        (currency,),
    ).fetchall()
    months = [r[0] for r in rows]
    if not months:
        return None, None
    if len(months) == 1:
        return None, months[0]
    return months[-2], months[-1]


def build_questions(db, currency="usd"):
    prev, month = latest_months(db, currency)
    if month is None:
        return []
    rev = db.execute(
        "SELECT gross, refunded, net, orders, aov FROM monthly_revenue WHERE month = ? AND currency = ?",
        (month, currency),
    ).fetchone()
    prev_net = None
    if prev:
        prev_net = db.execute(
            "SELECT net FROM monthly_revenue WHERE month = ? AND currency = ?",
            (prev, currency),
        ).fetchone()[0]
    subs = db.execute(
        "SELECT active_end, mrr, churned FROM monthly_subscriptions WHERE month = ? AND currency = ?",
        (month, currency),
    ).fetchone() or (0, 0, 0)

    cur = currency.upper()
    questions = [
        ("q1", f"What was gross revenue in {cur} for {month}?", rev[0], "money"),
        ("q2", f"How much was refunded in {cur} during {month}?", rev[1], "money"),
        ("q3", f"What was net revenue in {cur} for {month}?", rev[2], "money"),
        ("q4", f"How many successful {cur} orders were there in {month}?", rev[3], "count"),
        ("q5", f"What was the average order value in {cur} for {month}?", rev[4], "money"),
        ("q6", f"What was MRR in {cur} at the end of {month}, or today if the month is not over?", subs[1], "money"),
        ("q7", f"How many paying {cur} subscriptions were active at the end of {month}, or today if the month is not over?", subs[0], "count"),
        ("q8", f"How many paying {cur} subscriptions ended during {month}?", subs[2], "count"),
    ]
    if prev_net:
        change = round((rev[2] - prev_net) / prev_net * 100, 1)
        questions.append(
            ("q9", f"By what percent did {cur} net revenue change from {prev} to {month}?", change, "percent")
        )
    return [{"id": q[0], "question": q[1], "answer": q[2], "kind": q[3]} for q in questions]


def to_number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    numbers = re.findall(r"-?\d+(?:\.\d+)?", str(value).replace(",", ""))
    if len(numbers) != 1:
        return None
    return float(numbers[0])


def is_right(expected, got, kind):
    if got is None:
        return False
    if kind == "count":
        return got == expected
    if kind == "percent":
        return abs(got - expected) <= 0.1
    return abs(got - expected) <= max(0.01, abs(expected) * MONEY_TOLERANCE)


def score(questions, answers):
    rows = []
    for q in questions:
        got = to_number(answers[q["id"]]) if q["id"] in answers else None
        rows.append({
            "id": q["id"],
            "expected": q["answer"],
            "got": got,
            "right": is_right(q["answer"], got, q["kind"]),
        })
    right = sum(1 for r in rows if r["right"])
    return rows, right


def save_questions(questions, path):
    public = [{"id": q["id"], "question": q["question"]} for q in questions]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(public, f, indent=2)


def load_answers(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)
