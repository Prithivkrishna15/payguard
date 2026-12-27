-- One row per item and decision moment. Every feature uses only events at or
-- before decision_at (tests/test_features.py proves this by deleting the future).
--   receipt: first goods receipt, invoice not yet recorded  (the useful moment)
--   invoice: first invoice, receipt already recorded        (for comparison)
CREATE TABLE review_case AS
SELECT 'receipt' AS timing, item_key, first_receipt_at AS decision_at
FROM item_milestone
WHERE receipt_expected AND first_receipt_at >= '2018-01-01' AND ordered_at <= first_receipt_at
  AND (first_invoice_at IS NULL OR first_invoice_at > first_receipt_at)
UNION ALL
SELECT 'invoice', item_key, first_invoice_at
FROM item_milestone
WHERE receipt_expected AND first_invoice_at >= '2018-01-01' AND ordered_at <= first_invoice_at
  AND first_receipt_at <= first_invoice_at;

-- Running counts per vendor, spend area and buyer. A receipt and a manual unblock are
-- both known the moment they happen, so the ratio never relies on unfinished cases.
CREATE TEMP TABLE history AS
WITH fact AS (
    SELECT item_key, first_receipt_at AS ts, 1 AS receipts, 0 AS unblocks
    FROM item_milestone WHERE receipt_expected AND first_receipt_at IS NOT NULL
    UNION ALL
    SELECT item_key, first_manual_unblock_at, 0, 1
    FROM item_milestone WHERE receipt_expected AND first_manual_unblock_at IS NOT NULL),
keyed AS (
    SELECT k.kind, k.key, ts, sum(receipts) AS receipts, sum(unblocks) AS unblocks
    FROM fact JOIN item_milestone m USING (item_key) JOIN purchase_item i USING (item_key),
         LATERAL (VALUES ('vendor', m.vendor_id), ('area', coalesce(i.sub_spend_area, '')),
                         ('buyer', m.ordered_by)) AS k(kind, key)
    GROUP BY ALL)
SELECT kind, key, ts,
       sum(receipts) OVER w AS receipts, sum(unblocks) OVER w AS unblocks
FROM keyed WINDOW w AS (PARTITION BY kind, key ORDER BY ts);

CREATE TABLE feature AS
WITH activity_so_far AS (
    SELECT c.timing, c.item_key,
           count(*) FILTER (activity = 'Change Price')    AS price_changes,
           count(*) FILTER (activity = 'Change Quantity') AS quantity_changes,
           count(*) FILTER (activity = 'Receive Order Confirmation') AS confirmations,
           count(*) FILTER (activity = 'Create Purchase Requisition Item') AS requisitions,
           count(*) FILTER (activity = 'Record Goods Receipt') AS receipts_so_far,
           bool_or(activity = 'Record Goods Receipt' AND NOT by_person)::INT AS receipt_by_system
    FROM review_case c JOIN event e ON e.item_key = c.item_key AND e.event_ts <= c.decision_at
    GROUP BY ALL),
order_size AS (
    SELECT c.timing, c.item_key, count(*) AS items_on_order
    FROM review_case c JOIN purchase_item i USING (item_key)
    JOIN purchase_item sibling ON sibling.po_id = i.po_id
    JOIN item_milestone sm ON sm.item_key = sibling.item_key AND sm.ordered_at <= c.decision_at
    GROUP BY ALL)
SELECT c.timing, c.item_key, c.decision_at, m.vendor_id, m.ordered_at, m.order_value,
       i.item_category, i.item_type, i.document_type, i.spend_class, i.spend_area, i.sub_spend_area,
       date_diff('hour', m.ordered_at, c.decision_at) / 24.0 AS days_since_order,
       isodow(c.decision_at) AS weekday,
       a.price_changes, a.quantity_changes, a.confirmations, a.requisitions, a.receipts_so_far,
       a.receipt_by_system, o.items_on_order,
       coalesce(hv.receipts, 0) AS vendor_receipts, coalesce(hv.unblocks, 0) AS vendor_unblocks,
       coalesce(ha.receipts, 0) AS area_receipts,   coalesce(ha.unblocks, 0) AS area_unblocks,
       coalesce(hb.receipts, 0) AS buyer_receipts,  coalesce(hb.unblocks, 0) AS buyer_unblocks
FROM review_case c
JOIN item_milestone m USING (item_key)
JOIN purchase_item i USING (item_key)
JOIN activity_so_far a USING (timing, item_key)
JOIN order_size o USING (timing, item_key)
ASOF LEFT JOIN (SELECT * FROM history WHERE kind = 'vendor') hv
    ON hv.key = m.vendor_id AND hv.ts < c.decision_at
ASOF LEFT JOIN (SELECT * FROM history WHERE kind = 'area') ha
    ON ha.key = coalesce(i.sub_spend_area, '') AND ha.ts < c.decision_at
ASOF LEFT JOIN (SELECT * FROM history WHERE kind = 'buyer') hb
    ON hb.key = m.ordered_by AND hb.ts < c.decision_at;

-- Outcome, kept apart from the features: a person removes a payment block within
-- 60 days. NULL means the log ends before 60 days have passed.
CREATE TABLE outcome AS
SELECT c.timing, c.item_key,
       CASE WHEN c.decision_at + INTERVAL 60 DAY <= TIMESTAMPTZ '2019-01-18 00:00:00+00'
            THEN EXISTS (SELECT 1 FROM event e WHERE e.item_key = c.item_key AND e.by_person
                          AND e.activity = 'Remove Payment Block' AND e.event_ts > c.decision_at
                          AND e.event_ts <= c.decision_at + INTERVAL 60 DAY)::INT END AS needed_manual_unblock
FROM review_case c;
