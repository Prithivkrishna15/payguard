# Problem statement

## The decision

An accounts payable team can review a limited number of purchase order items each day.
**Which items should it review first?**

## Who uses it

- **Accounts payable lead:** works through the daily queue.
- **Internal auditor:** checks which controls failed and who decided what.
- **Procurement controller:** changes tolerances and sees the effect on workload.

## What the system does

1. Checks each item against the matching policy that applies to it.
2. Estimates the chance of a later problem, using only events known at that moment.
3. Ranks items by relative value at risk, within a fixed daily capacity.
4. Records the reviewer's decision.

## The four matching policies

The data provider defines these. A single rule for all items would raise false alarms.

| Policy | Invoice-based on receipt | Goods receipt required | Rule |
|---|---|---|---|
| 3-way, invoice after receipt | Yes | Yes | Order, receipt and invoice values must match |
| 3-way, invoice before receipt | No | Yes | Invoice may arrive early but stays blocked until receipt |
| 2-way | No | No | Invoice must match the order value; no receipt |
| Consignment | n/a | n/a | No invoice at item level |

One item can have many receipts and invoices. Rent, for example, may be one item with twelve of each.
Comparing single events would therefore be wrong.

## How we will judge success

- **Main measure:** share of at-risk value caught at a fixed review capacity.
- **Must beat:** random order, largest value first, and oldest first.
- **Test:** later months than those used to build the model.
- If the model does not beat simple sorting, we ship simple sorting and say so.

## What this project cannot claim

- **Full three-way value matching:** invoice amounts are not visible for most items.
- **Fraud found:** the data has no confirmed fraud labels.
- **Money saved:** values are scaled for anonymity, so only relative value is meaningful.
- **Approval failures:** the approval workflow is not in the data.
- **Current practice:** the orders were submitted in 2018.

## Answers so far

- What the first look at the data changed: [findings.md](findings.md)
- Whether prediction beats simple sorting (it does not): [controls-and-model.md](controls-and-model.md)

Source: [BPI Challenge 2019](https://icpmconference.org/2019/icpm-2019/contests-challenges/bpi-challenge-2019/), van Dongen, CC BY 4.0, DOI 10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1.
