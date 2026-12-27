-- name: does_value_change_within_an_item
WITH v AS (SELECT item_key, count(DISTINCT cumulative_value) AS n FROM purchase_event GROUP BY 1)
SELECT count(*) AS items, sum((n = 1)::INT) AS one_value_throughout,
       round(100.0 * avg((n = 1)::INT), 1) AS pct FROM v;

-- name: which_activities_change_the_value
WITH s AS (SELECT activity, cumulative_value - lag(cumulative_value)
                  OVER (PARTITION BY item_key ORDER BY event_seq) AS d FROM purchase_event)
SELECT activity, count(*) AS events, sum((d <> 0)::INT) AS value_changed,
       round(100.0 * avg((d <> 0)::INT), 1) AS pct_changed
FROM s WHERE d IS NOT NULL GROUP BY ALL HAVING value_changed > 100 ORDER BY value_changed DESC;

-- name: outcomes_after_first_invoice
-- Problems that surface within 60 days of the first recorded invoice.
-- Only invoices with 60 full days of follow-up (log ends mid January 2019).
WITH first_invoice AS (
    SELECT i.item_key, i.item_category, min(event_ts) AS invoiced_at
    FROM purchase_event JOIN purchase_item i USING (item_key)
    WHERE activity = 'Record Invoice Receipt' GROUP BY ALL),
eligible AS (SELECT * FROM first_invoice WHERE invoiced_at >= '2018-01-01' AND invoiced_at < '2018-11-15'),
later AS (
    SELECT f.item_key, f.item_category,
           coalesce(bool_or(activity = 'Remove Payment Block'), false) AS block_removed,
           coalesce(bool_or(activity = 'Cancel Invoice Receipt'), false) AS invoice_cancelled,
           coalesce(bool_or(activity = 'Change Price'), false) AS price_changed,
           coalesce(bool_or(activity = 'Clear Invoice'), false) AS cleared
    FROM eligible f LEFT JOIN purchase_event e
      ON e.item_key = f.item_key AND e.event_ts > f.invoiced_at AND e.event_ts <= f.invoiced_at + INTERVAL 60 DAY
    GROUP BY ALL)
SELECT item_category, count(*) AS items,
       round(100.0 * avg(block_removed::INT), 2) AS pct_block_removed,
       round(100.0 * avg(invoice_cancelled::INT), 2) AS pct_cancelled,
       round(100.0 * avg(price_changed::INT), 2) AS pct_price_changed,
       round(100.0 * avg((NOT cleared)::INT), 2) AS pct_not_cleared
FROM later GROUP BY ALL ORDER BY items DESC;

-- name: is_block_removal_just_the_missing_receipt_rule
WITH f AS (SELECT item_key, min(event_ts) AS invoiced_at FROM purchase_event
           WHERE activity = 'Record Invoice Receipt' GROUP BY 1),
x AS (SELECT f.item_key,
             bool_or(activity = 'Record Goods Receipt' AND event_ts <= invoiced_at) AS receipt_first,
             bool_or(activity = 'Remove Payment Block' AND event_ts > invoiced_at
                     AND event_ts <= invoiced_at + INTERVAL 60 DAY) AS block_removed
      FROM f JOIN purchase_event USING (item_key)
      WHERE invoiced_at >= '2018-01-01' AND invoiced_at < '2018-11-15' GROUP BY 1)
SELECT i.item_category, receipt_first AS receipt_already_recorded, count(*) AS items,
       round(100.0 * avg(block_removed::INT), 1) AS pct_block_removed
FROM x JOIN purchase_item i USING (item_key) GROUP BY ALL ORDER BY items DESC;

-- name: who_removes_payment_blocks
SELECT CASE WHEN user_id LIKE 'batch%' THEN 'batch' WHEN user_id = 'NONE' THEN 'none' ELSE 'person' END AS actor,
       count(*) AS events, count(DISTINCT user_id) AS users
FROM purchase_event WHERE activity = 'Remove Payment Block' GROUP BY 1 ORDER BY events DESC;

-- name: block_removal_rate_by_invoice_month
WITH f AS (SELECT item_key, min(event_ts) AS invoiced_at FROM purchase_event
           WHERE activity = 'Record Invoice Receipt' GROUP BY 1),
x AS (SELECT item_key, invoiced_at, bool_or(activity = 'Remove Payment Block' AND event_ts > invoiced_at
             AND event_ts <= invoiced_at + INTERVAL 60 DAY) AS y
      FROM f JOIN purchase_event USING (item_key)
      WHERE invoiced_at >= '2018-01-01' AND invoiced_at < '2018-11-15' GROUP BY ALL)
SELECT strftime(invoiced_at, '%Y-%m') AS invoice_month, count(*) AS items,
       round(100.0 * avg(y::INT), 1) AS pct_block_removed FROM x GROUP BY 1 ORDER BY 1;

-- name: vendor_history_signal
-- Does a vendor's Jan-Jun block rate say anything about Jul-Oct? (vendors with 20+ in both)
WITH f AS (SELECT item_key, vendor_id, min(event_ts) AS invoiced_at FROM purchase_event
           JOIN purchase_item USING (item_key) WHERE activity = 'Record Invoice Receipt' GROUP BY ALL),
x AS (SELECT item_key, vendor_id, invoiced_at, bool_or(activity = 'Remove Payment Block' AND event_ts > invoiced_at
             AND event_ts <= invoiced_at + INTERVAL 60 DAY)::INT AS y
      FROM f JOIN purchase_event USING (item_key) WHERE invoiced_at >= '2018-01-01' AND invoiced_at < '2018-11-01' GROUP BY ALL),
v AS (SELECT vendor_id, avg(y) FILTER (invoiced_at < '2018-07-01') AS early, avg(y) FILTER (invoiced_at >= '2018-07-01') AS late
      FROM x GROUP BY 1 HAVING count(*) FILTER (invoiced_at < '2018-07-01') >= 20 AND count(*) FILTER (invoiced_at >= '2018-07-01') >= 20)
SELECT count(*) AS vendors, round(corr(early, late), 2) AS correlation FROM v;

-- name: last_events
SELECT event_ts::DATE AS day, count(*) AS events FROM purchase_event
WHERE event_ts >= '2019-01-12' GROUP BY 1 ORDER BY 1 LIMIT 12;

-- name: person_or_batch_when_receipt_was_already_recorded
WITH f AS (SELECT item_key, min(event_ts) AS invoiced_at FROM purchase_event
           WHERE activity = 'Record Invoice Receipt' GROUP BY 1),
x AS (SELECT item_key, invoiced_at,
             bool_or(activity = 'Record Goods Receipt' AND event_ts <= invoiced_at) AS receipt_first,
             bool_or(activity = 'Remove Payment Block' AND user_id NOT LIKE 'batch%' AND event_ts > invoiced_at
                     AND event_ts <= invoiced_at + INTERVAL 60 DAY) AS by_person,
             bool_or(activity = 'Remove Payment Block' AND user_id LIKE 'batch%' AND event_ts > invoiced_at
                     AND event_ts <= invoiced_at + INTERVAL 60 DAY) AS by_batch
      FROM f JOIN purchase_event USING (item_key)
      WHERE invoiced_at >= '2018-01-01' AND invoiced_at < '2018-11-15' GROUP BY ALL)
SELECT receipt_first AS receipt_already_recorded, count(*) AS items,
       round(100.0 * avg(by_person::INT), 1) AS pct_person, round(100.0 * avg(by_batch::INT), 1) AS pct_batch
FROM x GROUP BY 1 ORDER BY items DESC;
