import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

# token comes from the client credentials grant, it only works for dev stores in my own organization

API_VERSION = "2026-10"
RETRY_CODES = (429, 500, 502, 503, 504)


def get_settings():
    shop = os.environ.get("SHOPIFY_SHOP", "").strip().strip('"').lower().replace(".myshopify.com", "")
    client_id = os.environ.get("SHOPIFY_CLIENT_ID", "").strip().strip('"')
    secret = os.environ.get("SHOPIFY_CLIENT_SECRET", "").strip().strip('"')
    if not (shop and client_id and secret):
        raise SystemExit("set SHOPIFY_SHOP, SHOPIFY_CLIENT_ID and SHOPIFY_CLIENT_SECRET first")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", shop):
        raise SystemExit("SHOPIFY_SHOP should only be the store name, like my-store")
    return shop, client_id, secret


def get_token(shop, client_id, secret):
    body = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": secret,
    }).encode("utf-8")
    request = urllib.request.Request(
        f"https://{shop}.myshopify.com/admin/oauth/access_token", data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))["access_token"]
    except urllib.error.HTTPError as err:
        raise SystemExit(f"token request failed with {err.code}: {err.read().decode('utf-8')[:300]}")


def graphql(shop, token, query, variables=None, tries=3):
    body = json.dumps({"query": query, "variables": variables or {}}).encode("utf-8")
    request = urllib.request.Request(
        f"https://{shop}.myshopify.com/admin/api/{API_VERSION}/graphql.json", data=body,
        headers={"Content-Type": "application/json", "X-Shopify-Access-Token": token},
    )
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                result = json.loads(response.read().decode("utf-8"))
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
        throttled = any(e.get("extensions", {}).get("code") == "THROTTLED"
                        for e in result.get("errors", []))
        if throttled and attempt < tries - 1:
            time.sleep(2 ** attempt)
            continue
        return result


MONEY = "shopMoney { amount currencyCode }"

ORDERS_QUERY = """
query Orders($cursor: String) {
  orders(first: 50, after: $cursor, sortKey: CREATED_AT) {
    pageInfo { hasNextPage endCursor }
    nodes {
      id name createdAt processedAt cancelledAt test displayFinancialStatus currencyCode
      totalPriceSet { MONEY }
      totalReceivedSet { MONEY }
      totalRefundedSet { MONEY }
      netPaymentSet { MONEY }
      refunds { id createdAt processedAt totalRefundedSet { MONEY } }
    }
  }
}
""".replace("MONEY", MONEY)


def run_query(shop, token, query, variables=None):
    result = graphql(shop, token, query, variables)
    if result.get("errors"):
        raise SystemExit(f"shopify said: {result['errors'][0].get('message', '')}")
    return result["data"]


def fetch_orders(shop, token):
    orders = []
    cursor = None
    while True:
        page = run_query(shop, token, ORDERS_QUERY, {"cursor": cursor})["orders"]
        orders.extend(page["nodes"])
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]
    return orders


def pull():
    shop, client_id, secret = get_settings()
    token = get_token(shop, client_id, secret)
    scopes = run_query(shop, token, "{ currentAppInstallation { accessScopes { handle } } }")
    orders = fetch_orders(shop, token)
    print(f"pulled {len(orders)} shopify orders")
    return {
        "shopify_orders": orders,
        "shopify_scopes": [s["handle"] for s in scopes["currentAppInstallation"]["accessScopes"]],
    }


PROBES = {
    "shop": "{ shop { name currencyCode plan { partnerDevelopment } } }",
    "scopes": "{ currentAppInstallation { accessScopes { handle } } }",
    "orders": "{ orders(first: 1) { nodes { id name processedAt test } } }",
    "order money": "{ orders(first: 1) { nodes { totalPriceSet { shopMoney { amount currencyCode } } } } }",
    "order customer": "{ orders(first: 1) { nodes { customer { id } } } }",
    "order email": "{ orders(first: 1) { nodes { email } } }",
}


def probe():
    shop, client_id, secret = get_settings()
    token = get_token(shop, client_id, secret)
    print(f"got a token for {shop}")
    for name, query in PROBES.items():
        try:
            result = graphql(shop, token, query)
        except urllib.error.HTTPError as err:
            print(f"{name:15} http {err.code}")
            continue
        if result.get("errors"):
            print(f"{name:15} error: {result['errors'][0].get('message', '')[:200]}")
        else:
            print(f"{name:15} ok: {json.dumps(result['data'])[:200]}")


if __name__ == "__main__":
    probe()
