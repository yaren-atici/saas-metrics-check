import re

from metrics_check import checks, gold, html_report, sample_data, silver

# the html page has to be safe to open even when the data has something nasty in it


def build_page(tmp_path, bronze):
    db = silver.connect(":memory:")
    silver.load(db, bronze)
    gold.build(db)
    results = checks.run_all(db, bronze)
    path = tmp_path / "report.html"
    html_report.write_html(db, results, path, "test")
    return path.read_text(encoding="utf-8")


def bag(x):
    return {"shopMoney": {"amount": str(x), "currencyCode": "PLN"}}


def nasty_order():
    return {"id": "gid://shopify/Order/1", "name": "<script>alert(1)</script>",
            "createdAt": "2026-10-01T10:00:00Z", "processedAt": "2026-10-01T10:00:00Z",
            "cancelledAt": None, "test": False, "displayFinancialStatus": "PAID", "currencyCode": "PLN",
            "totalPriceSet": bag(10), "totalReceivedSet": bag(10), "totalRefundedSet": bag(0),
            "netPaymentSet": bag(5), "refunds": []}


def test_text_from_the_api_cannot_run_as_code(tmp_path):
    page = build_page(tmp_path, {"shopify_orders": [nasty_order()], "shopify_scopes": []})
    assert "<script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page


def test_attribute_breaking_ids_are_escaped_too(tmp_path):
    bad_id = 'ch_1"><img src=x onerror=alert(1)>'
    charge = {"id": bad_id, "customer": "cus_1", "billing_details": {}, "amount": 1000,
              "amount_captured": 1000, "amount_refunded": 500, "currency": "usd",
              "status": "succeeded", "captured": True, "disputed": False, "created": 1}
    page = build_page(tmp_path, {"customers": [], "subscriptions": [], "charges": [charge], "refunds": []})
    assert "<img" not in page
    assert "onerror=alert(1)&gt;" in page
    assert "&quot;&gt;&lt;img" in page


def test_page_loads_nothing_from_outside(tmp_path):
    page = build_page(tmp_path, sample_data.build())
    assert not re.search(r"(src|href)=\"https?://", page)
    assert "@import" not in page
    assert "url(" not in page


def test_page_has_every_section_and_the_nav_points_to_them(tmp_path):
    page = build_page(tmp_path, sample_data.build())
    for key in ["checks", "revenue", "stripe", "shopify", "subscriptions"]:
        assert f'id="{key}"' in page
        assert f'href="#{key}"' in page
    assert '<html lang="en">' in page
    assert 'name="viewport"' in page


def test_empty_parts_say_so(tmp_path):
    page = build_page(tmp_path, {"customers": [], "subscriptions": [], "charges": [], "refunds": []})
    assert "No data for this part yet." in page


def test_money_formatting():
    assert html_report.show("gross", 5934.0, "usd") == "5,934.00"
    assert html_report.show("gross", 4800.0, "jpy") == "4,800"
    assert html_report.show("churn_rate", 0.1818) == "18.18%"
    assert html_report.show("orders", 3) == 3
    assert html_report.show("aov", None) == ""


def test_summary_counts_match_the_checks(tmp_path):
    bronze = sample_data.build()
    page = build_page(tmp_path, bronze)
    assert "7 checks failed" in page


def test_browser_is_told_to_block_scripts_and_outside_loads(tmp_path):
    page = build_page(tmp_path, sample_data.build())
    policy = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', page).group(1)
    assert "default-src 'none'" in policy
    assert "script-src" not in policy
    assert "form-action 'none'" in policy


def test_no_customer_emails_end_up_on_the_page(tmp_path):
    bronze = sample_data.build()
    page = build_page(tmp_path, bronze)
    assert "@example.com" not in page
    assert "@" not in page.split("<body>")[1]


def test_source_name_reads_well(tmp_path):
    db = silver.connect(":memory:")
    silver.load(db, {"customers": [], "subscriptions": [], "charges": [], "refunds": []})
    gold.build(db)
    html_report.write_html(db, [], tmp_path / "r.html", "all")
    assert "Built from Stripe and Shopify data" in (tmp_path / "r.html").read_text(encoding="utf-8")
