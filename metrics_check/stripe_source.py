import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

# only test keys are allowed, i never want this touching a live account

API_URL = "https://api.stripe.com/v1/"
RETRY_CODES = (429, 500, 502, 503, 504)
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


def fetch_page(key, path, params, tries=3):
    url = API_URL + path + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers=headers(key))
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            if err.code in RETRY_CODES and attempt < tries - 1:
                time.sleep(2 ** attempt)
                continue
            raise
        except urllib.error.URLError:
            if attempt < tries - 1:
                time.sleep(2 ** attempt)
                continue
            raise


def fetch_all(key, path, extra):
    rows = []
    params = dict(extra)
    params["limit"] = 100
    while True:
        page = fetch_page(key, path, params)
        rows.extend(page["data"])
        if not page["has_more"] or not page["data"]:
            break
        params["starting_after"] = page["data"][-1]["id"]
    return rows


def pull(key):
    data = {}
    for name, extra in OBJECTS.items():
        data[name] = fetch_all(key, name, extra)
        print(f"pulled {len(data[name])} {name}")
    return data
