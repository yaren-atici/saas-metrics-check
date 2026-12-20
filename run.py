import argparse
import json
import sys
from pathlib import Path

from metrics_check import ai_eval, checks, gold, html_report, sample_data, shopify_source, silver, stripe_source

# bronze is kept exactly as it came, so every number can be traced back to the raw json


def save_bronze(bronze, folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name, rows in bronze.items():
        with open(folder / f"{name}.json", "w", encoding="utf-8") as f:
            json.dump(rows, f, indent=1)


def md(value):
    text = "" if value is None else str(value)
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return text.replace("|", "\\|").replace("\n", " ").replace("[", "\\[").replace("]", "\\]")


def table_lines(db, sql, headers):
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for row in db.execute(sql):
        lines.append("| " + " | ".join(md(v) for v in row) + " |")
    return lines


def write_report(db, results, path, source):
    lines = [f"# Metrics report ({source} data)", "", "## Data quality", ""]
    lines.append("| check | status | rows | detail |")
    lines.append("|---|---|---|---|")
    for r in results:
        lines.append(f"| {md(r['check'])} | {md(r['status'])} | {md(r['rows'])} | {md(r['detail'])} |")
    lines += ["", "## Revenue by month", ""]
    lines += table_lines(
        db,
        "SELECT month, currency, gross, refunded, net, orders, aov FROM monthly_revenue",
        ["month", "currency", "gross", "refunded", "net", "orders", "aov"],
    )
    lines += ["", "## Shopify sales by month", ""]
    lines += table_lines(
        db,
        "SELECT month, currency, gross, refunded, net, orders, aov FROM shop_monthly_sales",
        ["month", "currency", "gross", "refunded", "net", "orders", "aov"],
    )
    lines += ["", "## Revenue by source", ""]
    lines += table_lines(
        db,
        "SELECT source, month, currency, gross, refunded, net, orders FROM revenue_by_source ORDER BY month, source, currency",
        ["source", "month", "currency", "gross", "refunded", "net", "orders"],
    )
    lines += ["", "## Subscriptions by month", ""]
    lines += table_lines(
        db,
        "SELECT month, currency, active_start, active_end, mrr, churned, churn_rate FROM monthly_subscriptions",
        ["month", "currency", "active_start", "active_end", "mrr", "churned", "churn_rate"],
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_pipeline(source, data_dir):
    if source == "sample":
        bronze = sample_data.build()
    else:
        bronze = {}
        if source in ("stripe", "all"):
            bronze.update(stripe_source.pull(stripe_source.get_key()))
        if source in ("shopify", "all"):
            bronze.update(shopify_source.pull())
    save_bronze(bronze, data_dir / "bronze")

    db = silver.connect(data_dir / "metrics.db")
    try:
        silver.load(db, bronze)
    except (KeyError, TypeError, ValueError, AttributeError) as err:
        db.close()
        raise SystemExit(f"the api sent data in a shape this code does not expect: {err!r}")
    gold.build(db)
    results = checks.run_all(db, bronze)

    questions = ai_eval.build_questions(db)
    with open(data_dir / "golden.json", "w", encoding="utf-8") as f:
        json.dump(questions, f, indent=2)
    ai_eval.save_questions(questions, data_dir / "questions.json")

    write_report(db, results, data_dir / "report.md", source)
    html_report.write_html(db, results, data_dir / "report.html", source)
    db.close()
    return results


def score_answers(data_dir, answers_path):
    golden = data_dir / "golden.json"
    if not golden.exists():
        raise SystemExit(f"{golden} is missing, run the pipeline first")
    if not Path(answers_path).exists():
        raise SystemExit(f"{answers_path} is missing")
    with open(golden, encoding="utf-8") as f:
        questions = json.load(f)
    try:
        answers = ai_eval.load_answers(answers_path)
    except json.JSONDecodeError:
        raise SystemExit(f"{answers_path} is not valid json")
    if not isinstance(answers, dict):
        raise SystemExit("answers should be a json object like {\"q1\": 123}")
    rows, right = ai_eval.score(questions, answers)
    for r in rows:
        mark = "ok " if r["right"] else "bad"
        print(f"{mark} {r['id']}  expected {r['expected']}  got {r['got']}")
    print(f"{right} of {len(rows)} right")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description="check saas metrics against the raw data")
    parser.add_argument("--source", choices=["sample", "stripe", "shopify", "all"], default="sample")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--answers", help="json file with ai answers to score")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    if args.answers:
        score_answers(data_dir, args.answers)
        return

    results = run_pipeline(args.source, data_dir)
    for r in results:
        print(f"{r['status']:5} {r['check']:24} {r['rows']:4}  {r['detail']}")
    print(f"report written to {data_dir / 'report.md'} and {data_dir / 'report.html'}")


if __name__ == "__main__":
    main()
