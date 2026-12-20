import os
import urllib.parse
import urllib.request

from metrics_check import web

# only test keys are allowed, i never want this touching a live account

API_URL = "https://api.stripe.com/v1/"
STRIPE_VERSION = "2026-12-16.endive"

OBJECTS = {
    "customers": {},
    "subscriptions": {"status": "all"},
    "charges": {},
    "refunds": {},
}


def get_key():
    key = os.environ.get("STRIPE_API_KEY", "").strip().strip('"')
    if not (key.startswith("sk_test_") or key.startswith("rk_test_")):
        raise SystemExit("STRIPE_API_KEY has to be a test mode key (sk_test_ or rk_test_)")
    return key


def headers(key):
    return {"Authorization": "Bearer " + key, "Stripe-Version": STRIPE_VERSION}


def fetch_page(key, path, params):
    url = API_URL + path + "?" + urllib.parse.urlencode(params)
    return web.read_json(urllib.request.Request(url, headers=headers(key)))


def fetch_all(key, path, extra):
    rows = []
    seen = set()
    params = dict(extra)
    params["limit"] = 100
    while True:
        page = fetch_page(key, path, params)
        rows.extend(page["data"])
        if not page["has_more"] or not page["data"]:
            break
        last = page["data"][-1]["id"]
        if last in seen:
            raise SystemExit(f"stripe sent the same {path} page twice, stopping instead of looping")
        seen.add(last)
        params["starting_after"] = last
    return rows


def pull(key):
    data = {}
    for name, extra in OBJECTS.items():
        data[name] = fetch_all(key, name, extra)
        if any(row.get("livemode") for row in data[name]):
            raise SystemExit(f"got live {name} with a test key, stopping")
        print(f"pulled {len(data[name])} {name}")
    return data
