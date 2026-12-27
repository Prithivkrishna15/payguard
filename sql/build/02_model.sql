-- Clean layer. Raw rows are never changed; unusable events are listed with a reason.
CREATE TABLE excluded_event AS
SELECT item_key, event_seq, activity, event_ts,
       CASE WHEN event_ts < '2017-01-01' THEN 'dated before any plausible activity'
            ELSE 'dated after the log ends' END AS reason
FROM purchase_event
WHERE event_ts < '2017-01-01' OR event_ts >= '2019-01-19';

CREATE TABLE event AS
SELECT item_key || '#' || event_seq AS event_id, item_key, event_seq, activity, event_ts, user_id,
       user_id LIKE 'user%' AS by_person
FROM purchase_event ANTI JOIN excluded_event USING (item_key, event_seq);

-- One row per item: the milestones that rules and features refer to.
CREATE TABLE item_milestone AS
SELECT i.item_key, i.vendor_id, i.item_category,
       i.item_category LIKE '3-way%'                                         AS receipt_expected,
       min(e.event_ts) FILTER (e.activity = 'Create Purchase Order Item')    AS ordered_at,
       min(e.event_ts) FILTER (e.activity = 'Record Goods Receipt')          AS first_receipt_at,
       min(e.event_ts) FILTER (e.activity = 'Record Invoice Receipt')        AS first_invoice_at,
       min(e.event_ts) FILTER (e.activity = 'Vendor creates invoice')        AS first_vendor_invoice_at,
       min(e.event_ts) FILTER (e.activity = 'Remove Payment Block' AND e.by_person) AS first_manual_unblock_at,
       arg_min(e.user_id, e.event_seq) FILTER (e.activity = 'Create Purchase Order Item') AS ordered_by,
       -- The source stamps one (final) order value on nearly every event.
       (SELECT arg_min(r.cumulative_value, r.event_seq) FROM purchase_event r
         WHERE r.item_key = i.item_key AND r.activity = 'Create Purchase Order Item') AS order_value
FROM purchase_item i LEFT JOIN event e USING (item_key)
GROUP BY ALL;
