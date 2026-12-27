-- name: matching_policies
SELECT item_category, gr_based_invoicing AS gr_based, goods_receipt_required AS gr_required,
       count(*) AS items, round(100.0 * count(*) / sum(count(*)) OVER (), 1) AS pct
FROM purchase_item GROUP BY ALL ORDER BY items DESC;

-- name: activities
SELECT activity, count(*) AS events, count(DISTINCT item_key) AS items,
       round(100.0 * count(DISTINCT item_key) / (SELECT count(*) FROM purchase_item), 2) AS pct_items
FROM purchase_event GROUP BY ALL ORDER BY items DESC;

-- name: events_by_year
SELECT year(event_ts) AS year, count(*) AS events, count(DISTINCT item_key) AS items
FROM purchase_event GROUP BY ALL ORDER BY year;

-- name: created_by_month_and_cleared
WITH item AS (
    SELECT item_key,
           min(event_ts) FILTER (activity = 'Create Purchase Order Item') AS created,
           bool_or(activity = 'Clear Invoice') AS cleared,
           bool_or(activity = 'Record Invoice Receipt') AS invoiced
    FROM purchase_event GROUP BY item_key)
SELECT strftime(created, '%Y-%m') AS created_month, count(*) AS items,
       round(100.0 * avg(invoiced::INT), 1) AS pct_invoiced,
       round(100.0 * avg(cleared::INT), 1) AS pct_cleared
FROM item GROUP BY ALL ORDER BY created_month;

-- name: source_order_vs_time_order
SELECT count(*) AS adjacent_pairs, sum((event_ts < prev)::INT) AS goes_back_in_time,
       sum((event_ts = prev)::INT) AS same_timestamp
FROM (SELECT event_ts, lag(event_ts) OVER (PARTITION BY item_key ORDER BY event_seq) AS prev
      FROM purchase_event) WHERE prev IS NOT NULL;

-- name: value_quality
SELECT count(*) AS events, sum((cumulative_value < 0)::INT) AS negative,
       sum((cumulative_value = 0)::INT) AS zero, median(cumulative_value) AS median,
       quantile_cont(cumulative_value, 0.99) AS p99, max(cumulative_value) AS maximum
FROM purchase_event;

-- name: concentration
SELECT count(DISTINCT company) AS companies, count(DISTINCT vendor_id) AS vendors,
       count(DISTINCT document_type) AS document_types,
       (SELECT count(DISTINCT user_id) FROM purchase_event) AS users,
       (SELECT round(100.0 * max(n) / sum(n), 1) FROM (SELECT count(*) n FROM purchase_item GROUP BY company))
           AS pct_items_largest_company
FROM purchase_item;
