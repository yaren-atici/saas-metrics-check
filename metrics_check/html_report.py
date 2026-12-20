import html
from datetime import datetime, timezone

from metrics_check.silver import ZERO_DECIMAL

# everything that comes from the apis goes through html.escape before it touches the page

STYLE = """
:root {
  --bg: #f6f4ef;
  --panel: #fbfaf7;
  --text: #1d1d1b;
  --muted: #5d5b55;
  --line: #dcd7cb;
  --accent: #1f5f8b;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: 16px;
  line-height: 1.5;
}
a { color: var(--accent); }
a:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.skip { position: absolute; left: -9999px; }
.skip:focus { left: 16px; top: 16px; background: var(--panel); padding: 8px; }
nav {
  border-bottom: 1px solid var(--line);
  background: var(--panel);
}
nav ul {
  list-style: none;
  margin: 0 auto;
  padding: 16px 24px;
  max-width: 1040px;
  display: flex;
  flex-wrap: wrap;
  gap: 24px;
}
nav li:first-child { font-weight: 600; margin-right: auto; }
@media (max-width: 640px) {
  nav ul { gap: 8px 16px; }
  nav li:first-child { width: 100%; }
  h1 { font-size: 28px; }
}
main { max-width: 1040px; margin: 0 auto; padding: 32px 24px 64px; }
h1 { font-size: 32px; margin: 0 0 8px; }
h2 { font-size: 24px; margin: 48px 0 16px; }
.meta { color: var(--muted); margin: 0 0 24px; }
.summary { margin: 0; padding: 16px 24px; background: var(--panel); border: 1px solid var(--line); border-radius: 4px; }
.table-wrap { overflow-x: auto; border: 1px solid var(--line); border-radius: 4px; background: var(--panel); }
table { border-collapse: collapse; width: 100%; min-width: 640px; font-variant-numeric: tabular-nums; }
th, td { text-align: left; padding: 8px 16px; border-bottom: 1px solid var(--line); vertical-align: top; white-space: nowrap; }
th { font-weight: 600; color: var(--muted); font-size: 14px; }
tr:last-child td { border-bottom: none; }
td.num, th.num { text-align: right; }
.fail { color: var(--accent); font-weight: 700; }
.warn { font-weight: 600; }
.pass { color: var(--muted); }
.empty { color: var(--muted); padding: 16px; margin: 0; }
"""

SOURCES = {"all": "Stripe and Shopify", "stripe": "Stripe", "shopify": "Shopify", "sample": "sample"}

NUMERIC = {"gross", "refunded", "net", "orders", "aov", "mrr", "churned", "churn_rate",
           "active_start", "active_end", "rows"}
MONEY = {"gross", "refunded", "net", "aov", "mrr"}


def esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def show(column, value, currency=""):
    if value is None:
        return ""
    if column in MONEY:
        if currency in ZERO_DECIMAL:
            return f"{value:,.0f}"
        return f"{value:,.2f}"
    if column == "churn_rate":
        return f"{value * 100:.2f}%"
    return value


def table(headers, rows, status_column=None):
    if not rows:
        return '<div class="table-wrap"><p class="empty">No data for this part yet.</p></div>'
    head = "".join(
        f'<th scope="col" class="{"num" if h in NUMERIC else ""}">{esc(h)}</th>' for h in headers
    )
    body = []
    for row in rows:
        currency = row[headers.index("currency")] if "currency" in headers else ""
        cells = []
        for h, value in zip(headers, row):
            css = "num" if h in NUMERIC else ""
            if h == status_column:
                css = esc(value)
            cells.append(f'<td class="{css}">{esc(show(h, value, currency))}</td>')
        body.append("<tr>" + "".join(cells) + "</tr>")
    return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'


def query(db, sql):
    return db.execute(sql).fetchall()


def write_html(db, results, path, source):
    made = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    counts = {s: sum(1 for r in results if r["status"] == s) for s in ("fail", "warn", "pass")}
    check_rows = [(r["check"], r["status"], r["rows"], r["detail"]) for r in results]

    sections = [
        ("checks", "Checks", "Data quality", table(["check", "status", "rows", "detail"], check_rows, "status")),
        ("revenue", "Revenue", "Revenue by source", table(
            ["source", "month", "currency", "gross", "refunded", "net", "orders"],
            query(db, "SELECT source, month, currency, gross, refunded, net, orders FROM revenue_by_source "
                      "ORDER BY month, source, currency"))),
        ("stripe", "Stripe", "Stripe revenue by month", table(
            ["month", "currency", "gross", "refunded", "net", "orders", "aov"],
            query(db, "SELECT month, currency, gross, refunded, net, orders, aov FROM monthly_revenue"))),
        ("shopify", "Shopify", "Shopify sales by month", table(
            ["month", "currency", "gross", "refunded", "net", "orders", "aov"],
            query(db, "SELECT month, currency, gross, refunded, net, orders, aov FROM shop_monthly_sales"))),
        ("subscriptions", "Subscriptions", "Subscriptions by month", table(
            ["month", "currency", "active_start", "active_end", "mrr", "churned", "churn_rate"],
            query(db, "SELECT month, currency, active_start, active_end, mrr, churned, churn_rate "
                      "FROM monthly_subscriptions"))),
    ]

    nav = "".join(f'<li><a href="#{key}">{esc(label)}</a></li>' for key, label, _, _ in sections)
    body = "".join(f'<section id="{key}"><h2>{esc(title)}</h2>{content}</section>'
                   for key, _, title, content in sections)
    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="Metrics and data quality report built from Stripe and Shopify data.">
<meta name="robots" content="noindex">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer">
<title>Metrics report</title>
<style>{STYLE}</style>
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<nav aria-label="Report sections"><ul><li>saas-metrics-check</li>{nav}</ul></nav>
<main id="main">
<h1>Metrics report</h1>
<p class="meta">Built from {esc(SOURCES.get(source, source))} data on {esc(made)}. All months are UTC.</p>
<p class="summary">{counts["fail"]} checks failed, {counts["warn"]} need a look and {counts["pass"]} passed.</p>
{body}
</main>
</body>
</html>
"""
    path.write_text(page, encoding="utf-8")
