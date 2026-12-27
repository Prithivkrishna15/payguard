# What the first look at the data changed

Figures come from [data-profile.md](data-profile.md) and [feasibility.md](feasibility.md).

## 1. Full value matching is not possible

The value field stays the same through all events for 98.2% of items. It behaves like the order value, not the amount on each invoice. So we usually cannot test whether an invoice amount equals the receipt amount.

**Decision:** test the *order and presence* of events (receipt before clearing, invoice before receipt, cancellations). Use the value only to rank items by relative size.

## 2. Payment blocks are the best outcome to predict, with one split

| Situation when the invoice is recorded | Items | Block later removed |
|---|---|---|
| Receipt missing (invoice-before-receipt policy) | 14,933 | 94.9% |
| Receipt recorded (invoice-before-receipt policy) | 151,403 | 18.1% |
| Receipt recorded (invoice-after-receipt policy) | 9,222 | 17.3% |

A missing receipt almost always means a block, because that is the policy. A model that "predicts" it has only learned the rule.

**Decision:** a simple rule handles missing receipts. The model covers only items whose receipt is already recorded.

There is some signal to work with: a vendor's block rate in January to June correlates 0.58 with its rate in July to October, across 326 vendors.

**Caution:** a block probably exists as soon as the invoice is recorded, but the data mostly shows only its *removal*. The useful moment to predict is therefore *before* the invoice arrives, for example at goods receipt. Week 3 must test that timing.

## 3. Recent orders are unfinished, not failed

About 87% of items created in January to July were cleared. For November it is 28%, and for December 5%. The log simply ends in mid-January 2019.

**Decision:** judge outcomes only where 60 full days of follow-up exist. The last usable invoice date is 14 November 2018.

## 4. A few dates are wrong

A small number of events are dated 1948 to 2015, and a few fall after the log ends.

**Decision:** keep them in the raw tables and exclude them with a recorded reason in the next layer.

## 5. One subsidiary dominates

One of four subsidiaries holds 99.6% of items.

**Decision:** drop the planned test across subsidiaries. Test on unseen vendors and later months instead.
