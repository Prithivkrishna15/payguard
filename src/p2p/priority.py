"""Priority engine: turn the warehouse into ranked daily review queues.

Policy 1 is the ranking that won the test in docs/controls-and-model.md:
smoothed vendor history x order value, 50 reviews a day. High-severity control
alerts are always added on top, because they are known breaches, not estimates.
"""

import duckdb

CAPACITY = 50
POLICY = {
    "version": 1,
    "description": "Vendor history (smoothed towards 10%) x order value; high-severity alerts always added",
    "capacity": CAPACITY,
}

SETUP = """
CREATE TEMP TABLE scored AS
SELECT f.item_key, f.decision_at::DATE AS day, f.order_value, f.vendor_receipts, f.vendor_unblocks,
       (f.vendor_unblocks + 2) / (f.vendor_receipts + 20) AS vendor_rate,
       vendor_rate * f.order_value AS priority,
       row_number() OVER (PARTITION BY f.decision_at::DATE
                          ORDER BY priority DESC, f.decision_at, f.item_key) AS rank
FROM feature f
WHERE f.timing = 'receipt' AND f.decision_at >= $start::DATE AND f.decision_at < $end::DATE + INTERVAL 1 DAY;

-- A vendor's document date is not visible until the company records the invoice.
CREATE TEMP TABLE visible_event AS
SELECT e.*, CASE WHEN e.activity IN ('Vendor creates invoice', 'Vendor creates debit memo')
    THEN (SELECT min(r.event_ts) FROM event r WHERE r.item_key = e.item_key AND r.event_ts >= e.event_ts
            AND r.activity IN ('Record Invoice Receipt', 'Record Subsequent Invoice', 'Cancel Invoice Receipt',
                               'Cancel Subsequent Invoice'))
    ELSE e.event_ts END AS known_at
FROM event e;

CREATE TEMP TABLE visible_alert AS
SELECT a.rule_id, a.item_key, a.severity, r.title, r.innocent_explanation,
       CASE WHEN a.rule_id = 'ORDER_AFTER_INVOICE' THEN greatest(a.detected_at, m.first_invoice_at)
            ELSE a.detected_at END AS known_at,
       (SELECT list(l.event_id ORDER BY l.event_id) FROM alert_event l
         WHERE l.rule_id = a.rule_id AND l.item_key = a.item_key AND l.role = 'trigger') AS trigger_ids
FROM alert a JOIN control_rule r USING (rule_id) JOIN item_milestone m USING (item_key)
WHERE a.rule_id <> 'ORDER_AFTER_INVOICE' OR m.first_invoice_at IS NOT NULL;

CREATE TEMP TABLE queued AS
SELECT day, 'risk' AS lane, rank, item_key, priority FROM scored WHERE rank <= $capacity
UNION ALL
SELECT day, 'control', row_number() OVER (PARTITION BY day ORDER BY order_value DESC, item_key), item_key, order_value
FROM (SELECT known_at::DATE AS day, item_key, any_value(m.order_value) AS order_value
      FROM visible_alert JOIN item_milestone m USING (item_key)
      WHERE severity = 'high' AND known_at >= $start::DATE AND known_at < $end::DATE + INTERVAL 1 DAY
      GROUP BY ALL);
"""

DAYS = """
SELECT day, count(*) FILTER (item_key IN (SELECT item_key FROM scored)) AS candidates,
       coalesce(sum(priority) FILTER (rank <= $capacity) / nullif(sum(priority), 0), 0) AS expected_share
FROM (SELECT day, item_key, priority, rank FROM scored
      UNION ALL SELECT day, NULL, NULL, NULL FROM queued)
GROUP BY day ORDER BY day
"""

CASES = """
SELECT q.day, q.lane, q.rank, q.item_key, (q.day + INTERVAL 1 DAY)::TIMESTAMPTZ AS as_of, q.priority, m.order_value,
       {'vendor': i.vendor_id, 'order': i.po_id, 'policy': i.item_category, 'item_type': i.item_type,
        'spend_area': i.spend_area, 'sub_spend_area': i.sub_spend_area}::JSON::VARCHAR AS item,
       CASE WHEN q.lane = 'risk' THEN
         {'vendor_receipts': s.vendor_receipts::BIGINT, 'vendor_unblocks': s.vendor_unblocks::BIGINT,
          'vendor_rate': round(s.vendor_rate, 4)}::JSON::VARCHAR ELSE '{}' END AS reason,
       CASE WHEN q.lane = 'risk' THEN o.needed_manual_unblock::BOOLEAN END AS actual
FROM queued q JOIN purchase_item i USING (item_key) JOIN item_milestone m USING (item_key)
LEFT JOIN scored s ON s.item_key = q.item_key AND s.day = q.day
LEFT JOIN outcome o ON o.item_key = q.item_key AND o.timing = 'receipt'
ORDER BY q.day, q.lane, q.rank
"""

EVENTS = """
SELECT event_id, item_key, event_seq, activity, event_ts, known_at, user_id
FROM visible_event SEMI JOIN queued USING (item_key)
"""

ALERTS = """
SELECT rule_id, item_key, severity, title, innocent_explanation, known_at, trigger_ids
FROM visible_alert SEMI JOIN queued USING (item_key)
"""


def build(con: duckdb.DuckDBPyConnection, start: str, end: str, capacity: int = CAPACITY) -> dict[str, list[tuple]]:
    """Rank every day from start to end (inclusive). Returns rows ready to publish."""
    con.execute("SET TimeZone = 'UTC'")
    args = {"start": start, "end": end, "capacity": capacity}
    for statement in filter(str.strip, SETUP.split(";\n")):
        con.execute(statement, {k: v for k, v in args.items() if f"${k}" in statement})
    return {
        "days": con.execute(DAYS, {"capacity": capacity}).fetchall(),
        "cases": con.execute(CASES).fetchall(),
        "events": con.execute(EVENTS).fetchall(),
        "alerts": con.execute(ALERTS).fetchall(),
    }
