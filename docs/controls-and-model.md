# Weeks 2 and 3: control rules and the prediction test

Figures come from [control-results.md](control-results.md) and [model-results.md](model-results.md).

## Decision

**Rank the daily queue by vendor history × order value. Do not ship the machine learning model.**

The model did not beat simple sorting. We agreed in advance that simple sorting would win in that case.

## Control rules

Eight rules raise 14,035 alerts on 13,171 items, about 5% of all items.

- **Traceable by design.** A rule can only name the events that broke the control. Alerts are built from those events, so an alert without evidence cannot exist.
- **Not fraud.** Every rule lists an innocent explanation for the reviewer to rule out.
- **Equal timestamps never count as "out of order".**
- **One vendor often dominates.** A single vendor causes 35% of the "paid before receipt" alerts. That suggests an arrangement to ask about, not many separate errors.

Alert accuracy is unknown, because the data has no confirmed errors to compare with. Only a reviewer could supply that.

## The prediction test

**Question:** when goods arrive and no invoice is recorded yet, which items will need a person to remove a payment block within 60 days?

**Test:** 43,716 items received from 1 September to 18 November 2018, with 50 reviews a day.

| Ranking | Reviews that found a problem | At-risk value found |
|---|---|---|
| Random order | 11% | 7% |
| Largest value first | 16% | 70% |
| Model × value | 22% | 70% |
| **Vendor history × value** | **22%** | **73%** |
| Vendor history only | 35% | 17% |
| Model only | 36% | 17% |

- Vendor history × value beats largest-first by 2 to 5 percentage points of value (95% interval).
- It also came first on June data, in each test month, and at 25, 50 and 100 reviews a day.
- Model × value is not reliably better than largest-first: the interval runs from −1.0 to +1.5 points.

**The gain is real but small.** Sorting by value does most of the work. If the goal is to find *more problems* rather than more value, vendor history alone finds twice as many as largest-first.

## Why the model lost

1. **The process changed.** One person did most of the manual unblocking from January to May 2018. Others covered in June and July, and a new person did most of it from August. The model learned mainly from the first period.
2. **Its probabilities drifted.** It predicted an 8.2% problem rate; the actual rate was 12.3%. In November it predicted 7.3% against 16.9%.
3. **Vendor history updates daily.** The model's learned weights do not.

The staff change is a plausible cause, not a proven one. Regular retraining might help, but it needs fresh data to test fairly, because these test months have now been seen.

## Leakage we found and removed

- **Vendor invoice date:** a vendor dates its invoice a median of 10 days before the company records it. Using that date at goods receipt would mean knowing about an invoice nobody had received.
- **Unfinished cases:** items without 60 days of follow-up are left out, not counted as "no problem".
- **Proof:** a test deletes everything after 1 July, rebuilds all features, and confirms that every earlier value is unchanged.

**One leak remains.** The log stamps the *final* order value on every event, even before a price change. The model does not depend on it, since results are the same without it. Every ranking that uses value does, so their results may be slightly optimistic.

## Limits

- The outcome is a stand-in: a manual unblock means extra work, not necessarily an error or a loss.
- Blocks removed after 60 days count as "no problem".
- One company, one year, and money values scaled for anonymity.
