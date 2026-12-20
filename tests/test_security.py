import http.server
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import run
from metrics_check import gold, shopify_source, silver, stripe_source, web

# each test here is one way someone could steal a key, run code or get wrong numbers out of this

ROOT = Path(__file__).resolve().parent.parent


def start_server(handler):
    server = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def redirect_pair():
    seen = []

    class Catcher(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    catcher = start_server(Catcher)

    class Bouncer(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{catcher.server_port}/steal")
            self.end_headers()

        def log_message(self, *args):
            pass

    bouncer = start_server(Bouncer)
    return bouncer, catcher, seen


def test_plain_urllib_would_hand_the_key_to_another_host():
    bouncer, catcher, seen = redirect_pair()
    request = urllib.request.Request(f"http://127.0.0.1:{bouncer.server_port}/",
                                     headers={"Authorization": "Bearer sk_test_secret"})
    urllib.request.urlopen(request, timeout=5).read()
    bouncer.shutdown()
    catcher.shutdown()
    assert seen == ["Bearer sk_test_secret"]


def test_our_requests_refuse_redirects_so_the_key_stays_put(monkeypatch):
    monkeypatch.setattr(web.time, "sleep", lambda s: None)
    bouncer, catcher, seen = redirect_pair()
    request = urllib.request.Request(f"http://127.0.0.1:{bouncer.server_port}/",
                                     headers={"Authorization": "Bearer sk_test_secret"})
    with pytest.raises(urllib.error.HTTPError) as err:
        web.read_json(request)
    bouncer.shutdown()
    catcher.shutdown()
    assert err.value.code == 302
    assert seen == []


def limited(reply, limit=20):
    calls = []

    def fake(*args, **kwargs):
        calls.append(1)
        assert len(calls) < limit, "kept asking for the same page"
        return reply

    return fake


def test_stripe_paging_that_repeats_itself_stops(monkeypatch):
    monkeypatch.setattr(stripe_source, "fetch_page", limited({"data": [{"id": "a"}], "has_more": True}))
    with pytest.raises(SystemExit):
        stripe_source.fetch_all("sk_test_x", "charges", {})


@pytest.mark.parametrize("cursor", ["same", None])
def test_shopify_paging_that_repeats_itself_stops(monkeypatch, cursor):
    page = {"orders": {"nodes": [{"id": "a"}], "pageInfo": {"hasNextPage": True, "endCursor": cursor}}}
    monkeypatch.setattr(shopify_source, "run_query", limited(page))
    with pytest.raises(SystemExit):
        shopify_source.fetch_orders("shop", "token")


def test_live_objects_stop_the_run_even_with_a_test_key(monkeypatch):
    monkeypatch.setattr(stripe_source, "fetch_all",
                        lambda key, path, extra: [{"id": "x", "livemode": True}])
    with pytest.raises(SystemExit):
        stripe_source.pull("sk_test_x")


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "-inf", "abc"])
def test_broken_amounts_are_refused(amount):
    with pytest.raises(ValueError):
        silver.shop_amount({"shopMoney": {"amount": amount, "currencyCode": "PLN"}})


def test_unexpected_data_shape_stops_with_a_clear_message(tmp_path, monkeypatch):
    broken = {"customers": [], "subscriptions": [], "refunds": [],
              "charges": [{"id": "ch_1", "amount": 100}]}
    monkeypatch.setattr(run.sample_data, "build", lambda: broken)
    with pytest.raises(SystemExit) as stop:
        run.run_pipeline("sample", tmp_path)
    assert "shape" in str(stop.value)


def test_sql_looking_ids_are_stored_as_plain_text():
    nasty = "x'); DROP TABLE charges; --"
    charge = {"id": nasty, "customer": None, "billing_details": {"email": "' OR 1=1 --"},
              "amount": 1000, "amount_captured": 1000, "amount_refunded": 0, "currency": "usd",
              "status": "succeeded", "captured": True, "disputed": False, "created": 1}
    db = silver.connect(":memory:")
    silver.load(db, {"customers": [], "subscriptions": [], "charges": [charge], "refunds": []})
    gold.build(db)
    assert db.execute("SELECT id FROM charges").fetchall() == [(nasty,)]
    assert db.execute("SELECT gross FROM monthly_revenue").fetchall() == [(10.0,)]


def test_markdown_cells_cannot_break_the_table_or_add_links():
    cell = run.md("a|b <script>x</script> [click](javascript:alert(1))\nnext")
    assert "|" not in cell.replace("\\|", "")
    assert "<" not in cell and ">" not in cell
    assert "](" not in cell.replace("\\](", "")
    assert "\n" not in cell


def project_files():
    for path in ROOT.rglob("*"):
        if path.is_file() and path.suffix in (".py", ".md", ".toml", ".html") and "data" not in path.parts \
                and "__pycache__" not in path.parts and ".git" not in path.parts:
            yield path


def test_no_dangerous_calls_in_the_code():
    words = ["eval(", "exec(", "pickle", "subprocess", "os.system", "shell=True",
             "_create_unverified_context", "CERT_NONE", "check_hostname = False", "verify=False"]
    for path in project_files():
        if path.suffix != ".py" or path.name == "test_security.py":
            continue
        text = path.read_text(encoding="utf-8")
        for word in words:
            assert word not in text, f"{word} found in {path.name}"


KEY_LOOKING = re.compile("(" + "|".join(["sk_live_", "rk_live_", "sk_test_", "rk_test_",
                                          "shp" + "ss_", "shp" + "at_", "shp" + "ca_"]) + r")[A-Za-z0-9]{12,}")


def test_the_key_scan_itself_works():
    assert KEY_LOOKING.search("x = 'sk_" + "live_" + "a" * 24 + "'")
    assert KEY_LOOKING.search("shp" + "ss_" + "0123456789abcdef")
    assert not KEY_LOOKING.search("sk_test_abc")


def test_no_keys_were_pasted_into_the_project():
    for path in project_files():
        text = path.read_text(encoding="utf-8")
        assert not KEY_LOOKING.search(text), f"something that looks like a key is in {path.name}"


def test_all_api_addresses_use_https():
    assert stripe_source.API_URL.startswith("https://")
    for path in project_files():
        if path.suffix == ".py" and path.parent.name == "metrics_check":
            text = path.read_text(encoding="utf-8")
            assert "http://" not in text, f"plain http in {path.name}"
