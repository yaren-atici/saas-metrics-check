# saas-metrics-check

A small data pipeline that checks whether SaaS metrics like revenue, MRR, churn and average order value match the raw payment data they come from.

It pulls data from Stripe and Shopify, builds the metrics in bronze, silver and gold layers, runs data quality checks on every run and keeps the results in a history table. It also builds a set of questions with known answers, so an AI generated summary of the same data can be scored.

A short write up of what I found while testing it against real Stripe and Shopify test accounts is in [docs/index.html](docs/index.html).

## Why

The same Stripe account can give different revenue numbers depending on small choices. Is an authorized but uncaptured payment revenue? Does a refund lower the month of the sale or the month of the refund? Does a trial count in MRR? Is 4800 yen 48 yen? Dashboards make these choices silently. This project writes them down and checks the data against them.

## Layers

| layer | what it holds |
|---|---|
| bronze | JSON exactly as the Stripe API returned it, one file per object type |
| silver | SQLite tables with amounts in normal units, emails lowercased, duplicate ids dropped |
| gold | `monthly_revenue`, `monthly_subscriptions`, `shop_monthly_sales` and the `revenue_by_source` view that puts both sources side by side |
| dq_history | every check result from every run, with a timestamp |

Every run also writes `report.md` and `report.html` to the data folder. The html page loads nothing from outside, escapes every value that came from an API, and tells the browser to block scripts, so a strange order name cannot run as code. It shows ids and order numbers, not customer emails.

## Metric definitions

All months are UTC.

| metric | definition |
|---|---|
| gross | sum of `amount_captured` of charges with status `succeeded` and `captured` true |
| refunded | sum of refunds with status `succeeded`, counted in the month the refund was made |
| net | gross minus refunded |
| orders | number of charges counted in gross |
| aov | gross divided by orders |
| mrr | monthly list price of subscriptions that are paying at the last second of the month, or right now if the month is still running. Yearly prices are divided by 12, quantity is multiplied in. Metered prices are not guessed and are flagged instead |
| paying subscription | started, not ended, not in a trial, status not `incomplete` or `incomplete_expired`, has a readable price |
| churned | paying subscriptions that ended during the month. Cancelling during a trial is not churn |
| churn_rate | churned divided by paying subscriptions at the start of the month |

### Shopify

Shopify amounts are in the shop currency.

| metric | definition |
|---|---|
| gross | sum of `totalReceivedSet` of orders that are not test orders and have a financial status of `PAID`, `PARTIALLY_PAID`, `PARTIALLY_REFUNDED` or `REFUNDED` |
| month | the month of `processedAt`, which can be earlier than `createdAt` for imported orders |
| refunded | sum of refunds on non test orders, counted in the month of the refund's `processedAt` |
| net, orders, aov | same as for Stripe |

## Data quality checks

`fail` means a number is wrong or cannot be trusted. `warn` means the number follows the definition above but is easy to misread.

| check | level | finds |
|---|---|---|
| duplicate_ids | fail | the same id more than once in the raw data |
| orphan_refunds | fail | refunds pointing to a charge that does not exist |
| refund_mismatch | fail | charges where `amount_refunded` does not equal the sum of their refunds |
| over_refunded | fail | charges refunded for more than was captured |
| missing_price | fail | subscriptions with no items, an item without `unit_amount`, a metered item, or an item list that Stripe cut off |
| negative_amounts | fail | negative charges or refunds that are zero or below |
| guest_charges | warn | charges with no customer, and how many could be linked by email (customers sharing an email are only counted once) |
| mixed_currency | warn | more than one currency, nothing is converted |
| refund_other_month | warn | refunds made in a different month than the sale |
| refunds_without_charge | warn | refunds that are not tied to a charge, counted as refunded money but not matched to a sale |
| unsure_decimals | warn | charges in a three decimal currency (BHD, JOD, KWD, OMR, TND), whose amounts were divided by 100 without that rule being checked |
| not_fully_captured | warn | uncaptured or partly captured charges |
| disputed_charges | warn | disputed charges that are still counted |
| discounted_subscriptions | warn | subscriptions with a discount, mrr does not take it off |
| not_collecting | warn | `past_due`, `unpaid` or `paused` subscriptions that are still in mrr |
| shop_refund_mismatch | fail | orders where `totalRefundedSet` does not equal the sum of their refunds |
| shop_net_mismatch | fail | orders where received minus refunded does not equal `netPaymentSet` |
| shop_test_orders | warn | test orders, which are left out of every number |
| shop_not_paid | warn | pending, authorized, expired or voided orders, not counted as sales |
| shop_cancelled | warn | cancelled orders that were not fully refunded, the money kept is still counted |
| shop_backdated | warn | orders whose processed month is different from the month they were created |
| shop_history_window | warn | the app has no `read_all_orders` scope, so orders created more than 60 days ago are missing without any error |

## Checking AI answers

Every run writes `questions.json` (questions only) and `golden.json` (questions with answers from the gold tables). Questions are about the latest month with usd sales, and the month over month question is only added when there is a month before it. An answer counts only if it holds exactly one number, so "1,234.50 USD" is read as 1234.5 but "500 in 2026-12" is not read at all. Answers from any AI tool can be saved as a JSON object like `{"q1": "6942.67", "q4": 33}` and scored. Money answers may be off by 0.5 percent, percentages by 0.1 points, counts have to be exact.

## Sample data and tests

The sample data generator makes Stripe shaped data with five problems planted on purpose, plus the edge cases the warnings look for. The tests check three things:

- a small data set where every expected number was counted by hand
- the gold tables on the sample data compared with a second, plain Python version of the same metrics that does not use the SQL
- every planted problem is found exactly once

`seed_shopify.py` does the same for a Shopify development store: nine orders over three months in PLN, with a full refund, a partial refund in the next month, a pending order, a test order and orders processed earlier than they were created. It refuses to run on a store that is not a development store, and it can continue where it stopped if a run breaks halfway.

`seed_stripe.py` fills an empty Stripe test sandbox with payments whose totals are known in advance (subscriptions, a trial, a cancellation, full and partial refunds, guest payments, an uncaptured hold, a partial capture, a dispute, a declined card, euro and yen). Running the pipeline on that sandbox checks the code against real API responses instead of only the sample generator.

On a Stripe test sandbox running API version 2026-12-16.endive, every number in the report matched the totals the seed script expected: usd gross 1171.00, refunded 150.00, net 1021.00, 10 orders, MRR 147.83, 3 paying subscriptions, 1 churned subscription and no failed checks.

After the first four subscription payments (626.00 usd) the Stripe dashboard showed a gross volume of PLN 2,601.12, because it converts every payment to the account currency. This pipeline keeps each charge in its own currency, so the two views give different numbers for the same payments.

The tests were also checked by breaking the pipeline on purpose (counting uncaptured payments, counting trials in MRR, dividing yen by 100 and so on) and making sure at least one test fails each time.

## Keys and data

- Keys are only read from environment variables (`STRIPE_API_KEY`, `SHOPIFY_SHOP`, `SHOPIFY_CLIENT_ID`, `SHOPIFY_CLIENT_SECRET`). Nothing is written to a file and nothing is printed, including in error messages.
- `SHOPIFY_SHOP` has to be a plain store name. Anything else is refused, so the client secret can only ever be sent to a `myshopify.com` address.
- The Stripe API version is pinned to `2026-12-16.endive` and the Shopify one to `2026-10`, so field meanings do not change when the account default moves.
- The `data` folder holds raw API responses and the SQLite database. On a real account these include customer emails, so the folder should stay out of version control.
- Server errors (429 and 5xx) and dropped connections are retried a few times with a growing wait. A wrong key is not retried.
- Redirects are refused. Python's urllib would otherwise send the `Authorization` header on to whatever host a redirect points at, and `tests/test_security.py` shows that happening with two local servers.
- Paging stops with an error if an API sends the same page twice, so a broken cursor cannot loop forever.
- A Stripe object with `livemode` set stops the run, even though only test keys are accepted.
- Shopify amounts that are `NaN`, `Infinity` or not numbers stop the run instead of quietly spoiling every total.
- Data in an unexpected shape stops the run with a short message instead of half loading.
- Values in `report.md` are escaped so an order name cannot break a table or add a link, and `report.html` also has a content security policy that blocks scripts.
- The tests scan the project for anything that looks like a key and for `eval`, `exec`, `pickle`, `subprocess` or turned off certificate checks.

## Limits

- Stripe and Shopify for now. QuickBooks is planned.
- Shopify orders are read through an app with the client credentials grant, which only works for development stores in the same Shopify organization as the app.
- Only test mode keys are accepted (`sk_test_` or `rk_test_`). Live keys are refused.
- No currency conversion, every currency is reported on its own.
- Subscription status is the current one. For past months the pipeline cannot know when a subscription became `past_due` or `paused`.
- MRR uses list prices. Discounts, taxes and usage based prices are not included.
- Disputes are only flagged and not subtracted.
- Shopify months are UTC. Shopify's own reports use the shop's time zone, so orders close to midnight can land in a different month there.
- Every run pulls the full history again. That is fine for test accounts but slow for an account with a lot of payments.
- The zero decimal currency list follows Stripe's documentation as of December 2026. UGX and ISK are sent with two decimals and are divided by 100.

## License

Copyright (c) 2026 Yaren Atıcı. All rights reserved.
