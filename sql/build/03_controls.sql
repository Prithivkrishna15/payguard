-- Control rules. A rule writes only to alert_event, naming the exact events that
-- broke the control ('trigger') and those that give context ('evidence').
-- Alerts are derived from those rows, so an alert without events cannot exist.
CREATE TABLE control_rule (
    rule_id VARCHAR PRIMARY KEY, version INTEGER NOT NULL, severity VARCHAR NOT NULL,
    title VARCHAR NOT NULL, innocent_explanation VARCHAR NOT NULL
);
INSERT INTO control_rule VALUES
('PAID_BEFORE_RECEIPT',     1, 'high',   'Invoice cleared before any goods receipt',
 'Receipt was recorded late, or the clearing offset a credit'),
('UNBLOCKED_BEFORE_RECEIPT',1, 'high',   'Person removed a payment block before any goods receipt',
 'Agreed prepayment'),
('EXTRA_CLEARING',          1, 'high',   'More clearings than invoices, credits and cancellations explain',
 'One invoice paid in parts'),
('ACTIVITY_AFTER_DELETION', 1, 'medium', 'Receipt, invoice or clearing on a deleted order item',
 'Item was deleted after delivery had started'),
('SAME_PERSON_INVOICE_UNBLOCK', 1, 'medium', 'Same person recorded the invoice and removed its payment block',
 'Small team, with a second check outside the system'),
('SAME_PERSON_ORDER_RECEIPT', 1, 'medium', 'Same person created the order and recorded the receipt',
 'Services confirmed by the requester'),
('PRICE_CHANGED_AFTER_INVOICE', 1, 'medium', 'Order price changed after the invoice was recorded',
 'Correction of a genuine pricing error'),
('ORDER_AFTER_INVOICE',     1, 'low',    'Order created at least one day after the vendor dated its invoice',
 'Urgent purchase, or a standing contract');

CREATE TABLE alert_event (
    rule_id  VARCHAR NOT NULL,
    item_key VARCHAR NOT NULL,
    event_id VARCHAR NOT NULL,
    role     VARCHAR NOT NULL CHECK (role IN ('trigger', 'evidence')),
    PRIMARY KEY (rule_id, event_id)
);

-- Comparisons are strict: events with equal timestamps are never treated as out of order.
INSERT INTO alert_event
SELECT 'PAID_BEFORE_RECEIPT', item_key, event_id, 'trigger'
FROM event JOIN item_milestone USING (item_key)
WHERE receipt_expected AND activity = 'Clear Invoice'
  AND (first_receipt_at IS NULL OR event_ts < first_receipt_at);

INSERT INTO alert_event
SELECT 'UNBLOCKED_BEFORE_RECEIPT', item_key, event_id, 'trigger'
FROM event JOIN item_milestone USING (item_key)
WHERE receipt_expected AND activity = 'Remove Payment Block' AND by_person
  AND (first_receipt_at IS NULL OR event_ts < first_receipt_at);

INSERT INTO alert_event
WITH running AS (
    SELECT *, sum((activity = 'Clear Invoice')::INT) OVER w AS clearings,
           sum((activity IN ('Record Invoice Receipt', 'Record Subsequent Invoice', 'Cancel Invoice Receipt',
                             'Cancel Subsequent Invoice', 'Vendor creates debit memo'))::INT) OVER w AS explained
    FROM event WINDOW w AS (PARTITION BY item_key ORDER BY event_ts))
SELECT 'EXTRA_CLEARING', item_key, event_id, 'trigger'
FROM running WHERE activity = 'Clear Invoice' AND clearings > explained;

INSERT INTO alert_event
WITH running AS (
    SELECT *, last_value(CASE WHEN activity = 'Delete Purchase Order Item' THEN true
                              WHEN activity = 'Reactivate Purchase Order Item' THEN false END IGNORE NULLS)
              OVER (PARTITION BY item_key ORDER BY event_ts GROUPS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)
              AS is_deleted
    FROM event)
SELECT 'ACTIVITY_AFTER_DELETION', item_key, event_id, 'trigger'
FROM running
WHERE is_deleted AND activity IN ('Record Goods Receipt', 'Record Invoice Receipt', 'Clear Invoice');

INSERT INTO alert_event
SELECT DISTINCT 'SAME_PERSON_INVOICE_UNBLOCK', u.item_key, u.event_id, 'trigger'
FROM event u JOIN event i ON i.item_key = u.item_key AND i.user_id = u.user_id
WHERE u.activity = 'Remove Payment Block' AND i.activity = 'Record Invoice Receipt' AND u.by_person;

INSERT INTO alert_event
SELECT DISTINCT 'SAME_PERSON_ORDER_RECEIPT', r.item_key, r.event_id, 'trigger'
FROM event r JOIN event o ON o.item_key = r.item_key AND o.user_id = r.user_id
WHERE r.activity = 'Record Goods Receipt' AND o.activity = 'Create Purchase Order Item' AND r.by_person;

INSERT INTO alert_event
SELECT 'PRICE_CHANGED_AFTER_INVOICE', item_key, event_id, 'trigger'
FROM event JOIN item_milestone USING (item_key)
WHERE activity = 'Change Price' AND event_ts > first_invoice_at;

INSERT INTO alert_event
SELECT 'ORDER_AFTER_INVOICE', item_key, event_id, 'trigger'
FROM event JOIN item_milestone USING (item_key)
WHERE activity = 'Create Purchase Order Item' AND event_ts::DATE > first_vendor_invoice_at::DATE;

-- Context: the events a reviewer needs beside each trigger.
INSERT INTO alert_event
WITH context(rule_id, activity) AS (VALUES
    ('PAID_BEFORE_RECEIPT', 'Record Goods Receipt'), ('PAID_BEFORE_RECEIPT', 'Record Invoice Receipt'),
    ('UNBLOCKED_BEFORE_RECEIPT', 'Record Goods Receipt'), ('UNBLOCKED_BEFORE_RECEIPT', 'Record Invoice Receipt'),
    ('EXTRA_CLEARING', 'Record Invoice Receipt'), ('EXTRA_CLEARING', 'Clear Invoice'),
    ('ACTIVITY_AFTER_DELETION', 'Delete Purchase Order Item'),
    ('SAME_PERSON_INVOICE_UNBLOCK', 'Record Invoice Receipt'),
    ('SAME_PERSON_ORDER_RECEIPT', 'Create Purchase Order Item'),
    ('PRICE_CHANGED_AFTER_INVOICE', 'Record Invoice Receipt'),
    ('ORDER_AFTER_INVOICE', 'Vendor creates invoice'))
SELECT DISTINCT a.rule_id, e.item_key, e.event_id, 'evidence'
FROM (SELECT DISTINCT rule_id, item_key FROM alert_event) a
JOIN context c USING (rule_id)
JOIN event e ON e.item_key = a.item_key AND e.activity = c.activity
ANTI JOIN alert_event t ON t.rule_id = a.rule_id AND t.event_id = e.event_id;

-- One alert per rule and item, dated at the first event that broke the control.
CREATE VIEW alert AS
SELECT a.rule_id || ':' || a.item_key AS alert_id, a.rule_id, any_value(r.version) AS rule_version,
       any_value(r.severity) AS severity, a.item_key,
       min(e.event_ts) FILTER (a.role = 'trigger') AS detected_at,
       count(*) FILTER (a.role = 'trigger') AS triggers
FROM alert_event a JOIN event e USING (event_id) JOIN control_rule r USING (rule_id)
GROUP BY a.rule_id, a.item_key;
