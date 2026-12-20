import json
import urllib.error
import urllib.parse
import urllib.request

from metrics_check import web
from metrics_check.stripe_source import API_URL, fetch_all, get_key, headers

# fills an empty test sandbox with payments i know the totals of, so the pipeline can be checked against real api data

EXPECTED = [
    "usd gross 1171.00, refunded 150.00, net 1021.00, orders 10, aov 117.10",
    "eur gross 35.00, jpy gross 4800",
    "mrr 147.83 usd, paying subscriptions at month end 3, churned this month 1",
    "checks: no fails, guest_charges 5 (1 linkable), not_fully_captured 2, disputed_charges 1",
]


def send(request):
    try:
        with web.OPENER.open(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        body = json.loads(err.read().decode("utf-8"))
        message = body.get("error", {}).get("message", "")
        print(f"stripe said {err.code} on {request.get_method()} {request.full_url}: {message}")
        raise


def post(key, path, params):
    data = urllib.parse.urlencode(params).encode("utf-8")
    return send(urllib.request.Request(API_URL + path, data=data, headers=headers(key)))


def delete(key, path):
    return send(urllib.request.Request(API_URL + path, method="DELETE", headers=headers(key)))


def make_customer(key, n):
    customer = post(key, "customers", {"email": f"user{n}@example.com", "name": f"Test User {n}"})
    card = post(key, "payment_methods/pm_card_visa/attach", {"customer": customer["id"]})
    return customer["id"], card["id"]


def make_price(key, name, amount, interval):
    return post(key, "prices", {
        "currency": "usd",
        "unit_amount": amount,
        "recurring[interval]": interval,
        "product_data[name]": name,
    })["id"]


def subscribe(key, customer, card, price, quantity=1, trial_days=0):
    params = {
        "customer": customer,
        "default_payment_method": card,
        "items[0][price]": price,
        "items[0][quantity]": quantity,
    }
    if trial_days:
        params["trial_period_days"] = trial_days
    sub = post(key, "subscriptions", params)
    print(f"subscription {sub['id']} {sub['status']}")
    return sub["id"]


def pay(key, amount, card, customer=None, currency="usd", manual=False):
    params = [
        ("amount", amount),
        ("currency", currency),
        ("payment_method", card),
        ("allowed_payment_method_types[]", "card"),
        ("confirm", "true"),
    ]
    if customer:
        params.append(("customer", customer))
    if manual:
        params.append(("capture_method", "manual"))
    intent = post(key, "payment_intents", params)
    print(f"payment {intent['id']} {amount} {currency} {intent['status']}")
    return intent["id"]


def guest_card(key, email):
    return post(key, "payment_methods", {
        "type": "card",
        "card[token]": "tok_visa",
        "billing_details[email]": email,
    })["id"]


def make_subscriptions(key):
    basic = make_price(key, "Basic", 2900, "month")
    pro = make_price(key, "Pro", 4900, "month")
    pro_year = make_price(key, "Pro yearly", 49000, "year")

    people = [make_customer(key, n) for n in range(1, 6)]
    (c1, card1), (c2, card2), (c3, card3), (c4, card4), (c5, card5) = people

    subscribe(key, c1, card1, basic, quantity=2)
    subscribe(key, c2, card2, pro)
    subscribe(key, c3, card3, pro_year)
    subscribe(key, c4, card4, pro, trial_days=14)
    leaving = subscribe(key, c5, card5, basic)
    delete(key, f"subscriptions/{leaving}")
    print(f"canceled {leaving}")
    return people


def find_people(key, customers):
    by_email = {c["email"]: c["id"] for c in customers}
    people = []
    for n in range(1, 6):
        customer = by_email[f"user{n}@example.com"]
        card = post(key, "payment_methods/pm_card_visa/attach", {"customer": customer})
        people.append((customer, card["id"]))
    return people


def main():
    key = get_key()
    customers = fetch_all(key, "customers", {})
    charges = fetch_all(key, "charges", {})
    emails = sorted(c["email"] for c in customers)
    first_half_done = emails == [f"user{n}@example.com" for n in range(1, 6)] and len(charges) == 4

    if not customers and not charges:
        people = make_subscriptions(key)
    elif first_half_done:
        print("subscriptions are already there from the first run, only adding the payments")
        people = find_people(key, customers)
    else:
        raise SystemExit("this sandbox has data this script did not make, the totals would not be known")

    (c1, card1), (c2, card2), (c3, card3), _, _ = people

    full = pay(key, 12000, card1, customer=c1)
    post(key, "refunds", {"payment_intent": full})
    part = pay(key, 8000, card2, customer=c2)
    post(key, "refunds", {"payment_intent": part, "amount": 3000})

    pay(key, 4500, guest_card(key, "user3@example.com"))
    pay(key, 6000, guest_card(key, "walkin@example.com"))

    pay(key, 10000, card3, customer=c3, manual=True)
    held = pay(key, 20000, card3, customer=c3, manual=True)
    post(key, f"payment_intents/{held}/capture", {"amount_to_capture": 15000})

    pay(key, 9000, "pm_card_createDispute")
    pay(key, 3500, "pm_card_visa", currency="eur")
    pay(key, 4800, "pm_card_visa", currency="jpy")

    try:
        pay(key, 7000, "pm_card_visa_chargeDeclined")
    except urllib.error.HTTPError as err:
        print(f"declined payment returned {err.code}, this one is supposed to fail")

    print()
    print("what the report should show for this month:")
    for line in EXPECTED:
        print("  " + line)


if __name__ == "__main__":
    main()
