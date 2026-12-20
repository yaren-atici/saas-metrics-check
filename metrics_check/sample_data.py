import random
from datetime import datetime, timezone

# fake stripe shaped data, a few problems are put in on purpose so the checks have something to find

PLANS = [
    {"id": "price_basic", "unit_amount": 2900, "interval": "month"},
    {"id": "price_pro", "unit_amount": 4900, "interval": "month"},
    {"id": "price_pro_year", "unit_amount": 49000, "interval": "year"},
]

PLANTED = {
    "duplicate_ids": 1,
    "orphan_refunds": 1,
    "refund_mismatch": 1,
    "over_refunded": 1,
    "missing_price": 1,
    "shop_refund_mismatch": 1,
    "shop_net_mismatch": 1,
}

LAST_DAY = datetime(2026, 12, 31, 23, 0, tzinfo=timezone.utc)


def ts(year, month, day, hour=12):
    return int(datetime(year, month, day, hour, tzinfo=timezone.utc).timestamp())


def make_customers(rng, count):
    customers = []
    for i in range(count):
        customers.append({
            "id": f"cus_{i:04d}",
            "object": "customer",
            "email": f"user{i}@example.com",
            "created": ts(2026, 6, rng.randint(1, 28)),
        })
    return customers


def make_subscriptions(rng, customers):
    subs = []
    for i, customer in enumerate(customers[:30]):
        plan = rng.choice(PLANS)
        start = ts(2026, rng.randint(7, 11), rng.randint(1, 28))
        item = {
            "id": f"si_{i:04d}",
            "quantity": rng.choice([1, 1, 1, 2]),
            "price": {
                "id": plan["id"],
                "unit_amount": plan["unit_amount"],
                "currency": "usd",
                "recurring": {"interval": plan["interval"], "interval_count": 1},
            },
        }
        subs.append({
            "id": f"sub_{i:04d}",
            "object": "subscription",
            "customer": customer["id"],
            "status": "active",
            "currency": "usd",
            "created": start,
            "start_date": start,
            "trial_end": None,
            "canceled_at": None,
            "ended_at": None,
            "discounts": [],
            "items": {"object": "list", "data": [item]},
        })

    for i in [3, 7, 12, 18, 25]:
        sub = subs[i]
        ended = sub["start_date"] + rng.randint(20, 60) * 86400
        ended = min(ended, ts(2026, 12, 20))
        sub["status"] = "canceled"
        sub["canceled_at"] = ended
        sub["ended_at"] = ended

    for i in [5, 20]:
        subs[i]["status"] = "trialing"
        subs[i]["trial_end"] = ts(2027, 1, 10)

    subs[9]["status"] = "past_due"
    subs[14]["discounts"] = ["di_sample_1"]
    subs[22]["status"] = "incomplete_expired"
    subs[22]["ended_at"] = subs[22]["start_date"] + 86400
    subs[28]["items"]["data"] = []
    return subs


def make_charge(charge_id, amount, created, customer, **changes):
    charge = {
        "id": charge_id,
        "object": "charge",
        "amount": amount,
        "amount_captured": amount,
        "amount_refunded": 0,
        "currency": "usd",
        "customer": customer["id"],
        "billing_details": {"email": customer["email"]},
        "created": created,
        "status": "succeeded",
        "paid": True,
        "captured": True,
        "refunded": False,
        "disputed": False,
    }
    charge.update(changes)
    return charge


def make_charges(rng, customers):
    charges = []
    for i in range(160):
        customer = rng.choice(customers)
        created = ts(2026, rng.randint(7, 12), rng.randint(1, 28), rng.randint(0, 23))
        charge = make_charge(f"ch_{i:05d}", rng.randint(15, 400) * 100, created, customer)
        roll = rng.random()
        if roll < 0.08:
            charge["status"] = "failed"
            charge["paid"] = False
            charge["captured"] = False
            charge["amount_captured"] = 0
        elif roll < 0.18:
            charge["customer"] = None
            if rng.random() < 0.5:
                charge["billing_details"]["email"] = f"guest{i}@example.com"
        elif roll < 0.22:
            charge["currency"] = "eur"
        charges.append(charge)

    charges.append(make_charge("ch_jpy_00001", 4800, ts(2026, 11, 14), customers[0], currency="jpy"))
    charges.append(make_charge("ch_hold_00001", 12000, ts(2026, 12, 9), customers[1],
                               captured=False, amount_captured=0))
    charges.append(make_charge("ch_part_00001", 10000, ts(2026, 12, 11), customers[2],
                               amount_captured=6000))
    charges.append(make_charge("ch_disp_00001", 8000, ts(2026, 10, 2), customers[3], disputed=True))
    return charges


def make_refunds(rng, charges):
    refunds = []
    paid = [c for c in charges if c["status"] == "succeeded" and c["currency"] == "usd"
            and c["amount_captured"] == c["amount"] and not c["disputed"]]
    picked = rng.sample(paid, 14)
    for i, charge in enumerate(picked):
        if i % 2 == 0:
            amount = charge["amount"]
        else:
            amount = charge["amount"] // 3
        created = charge["created"] + rng.randint(1, 20) * 86400
        created = min(created, int(LAST_DAY.timestamp()))
        refunds.append({
            "id": f"re_{i:04d}",
            "object": "refund",
            "charge": charge["id"],
            "amount": amount,
            "currency": charge["currency"],
            "created": created,
            "status": "succeeded",
        })
        charge["amount_refunded"] += amount
        charge["refunded"] = charge["amount_refunded"] == charge["amount"]
    return refunds, picked


def plant_problems(data, picked):
    charges = data["charges"]
    refunds = data["refunds"]

    charges.append(dict(charges[10]))

    refunds.append({
        "id": "re_orphan",
        "object": "refund",
        "charge": "ch_missing",
        "amount": 1500,
        "currency": "usd",
        "created": ts(2026, 12, 3),
        "status": "succeeded",
    })

    picked[1]["amount_refunded"] += 500

    full = picked[0]
    refunds.append({
        "id": "re_extra",
        "object": "refund",
        "charge": full["id"],
        "amount": 1000,
        "currency": "usd",
        "created": full["created"] + 86400,
        "status": "succeeded",
    })
    full["amount_refunded"] += 1000


def iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def money(amount):
    return {"shopMoney": {"amount": f"{amount:.2f}", "currencyCode": "PLN"}}


def shop_order(n, total, processed, created=None, test=False, status="PAID",
               received=None, refunds=(), customer="gid://shopify/Customer/1"):
    if received is None:
        received = total if status in ("PAID", "PARTIALLY_PAID") else 0
    refund_rows = []
    for i, (amount, when) in enumerate(refunds):
        refund_rows.append({
            "id": f"gid://shopify/Refund/{n}{i}",
            "createdAt": iso(when),
            "processedAt": iso(when),
            "totalRefundedSet": money(amount),
        })
    refunded = round(sum(a for a, _ in refunds), 2)
    if refunded and refunded >= received:
        status = "REFUNDED"
    elif refunded:
        status = "PARTIALLY_REFUNDED"
    return {
        "id": f"gid://shopify/Order/{n}",
        "name": f"#{1000 + n}",
        "createdAt": iso(created or processed),
        "processedAt": iso(processed),
        "cancelledAt": None,
        "test": test,
        "displayFinancialStatus": status,
        "currencyCode": "PLN",
        "customer": {"id": customer} if customer else None,
        "totalPriceSet": money(total),
        "totalReceivedSet": money(received),
        "totalRefundedSet": money(refunded),
        "netPaymentSet": money(round(received - refunded, 2)),
        "refunds": refund_rows,
    }


def make_shop_orders(rng):
    orders = []
    for n in range(1, 61):
        total = rng.randint(4000, 60000) / 100
        processed = ts(2026, rng.randint(10, 12), rng.randint(1, 28), rng.randint(0, 23))
        kind = rng.random()
        if kind < 0.05:
            orders.append(shop_order(n, total, processed, test=True))
        elif kind < 0.10:
            orders.append(shop_order(n, total, processed, status="PENDING"))
        elif kind < 0.15:
            orders.append(shop_order(n, total, processed, created=ts(2026, 12, 15)))
        elif kind < 0.25:
            when = min(processed + rng.randint(1, 25) * 86400, ts(2026, 12, 30))
            amount = total if rng.random() < 0.5 else round(total / 2, 2)
            orders.append(shop_order(n, total, processed, refunds=[(amount, when)]))
        elif kind < 0.30:
            orders.append(shop_order(n, total, processed, customer=None))
        else:
            orders.append(shop_order(n, total, processed))
    orders.append(shop_order(61, 300.00, ts(2026, 11, 20), status="PARTIALLY_PAID", received=120.00))
    orders.append(shop_order(62, 999.99, ts(2026, 12, 5), test=True))

    orders[3]["totalRefundedSet"] = money(float(orders[3]["totalRefundedSet"]["shopMoney"]["amount"]) + 10)
    orders[3]["netPaymentSet"] = money(float(orders[3]["netPaymentSet"]["shopMoney"]["amount"]) - 10)
    orders[7]["netPaymentSet"] = money(float(orders[7]["netPaymentSet"]["shopMoney"]["amount"]) + 5)
    return orders


def build(seed=42):
    rng = random.Random(seed)
    customers = make_customers(rng, 40)
    data = {
        "customers": customers,
        "subscriptions": make_subscriptions(rng, customers),
        "charges": make_charges(rng, customers),
    }
    refunds, picked = make_refunds(rng, data["charges"])
    data["refunds"] = refunds
    plant_problems(data, picked)
    data["shopify_orders"] = make_shop_orders(rng)
    data["shopify_scopes"] = ["read_orders", "write_orders"]
    return data
