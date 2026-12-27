-- name: alerts_by_rule
SELECT r.rule_id, r.severity, r.title, count(a.alert_id) AS alerts,
       round(1000.0 * count(a.alert_id) / (SELECT count(*) FROM purchase_item), 2) AS per_1000_items,
       r.innocent_explanation
FROM control_rule r LEFT JOIN alert a USING (rule_id) GROUP BY ALL ORDER BY alerts DESC;

-- name: items_by_number_of_rules_broken
SELECT rules, count(*) AS items FROM (SELECT item_key, count(*) AS rules FROM alert GROUP BY 1)
GROUP BY 1 ORDER BY 1;

-- name: who_is_behind_the_largest_rules
-- Share of alerts from the single busiest vendor: high values suggest an arrangement, not errors.
WITH v AS (SELECT rule_id, vendor_id, count(*) AS n FROM alert JOIN item_milestone USING (item_key) GROUP BY ALL)
SELECT rule_id, count(*) AS vendors, round(100.0 * max(n) / sum(n), 1) AS pct_from_top_vendor
FROM v GROUP BY 1 ORDER BY 3 DESC;

-- name: excluded_events
SELECT reason, activity, count(*) AS events FROM excluded_event GROUP BY ALL ORDER BY events DESC;

-- name: one_alert_traced_to_its_events
SELECT a.alert_id, e.event_id, role, activity, event_ts, user_id
FROM alert a JOIN alert_event l USING (rule_id, item_key) JOIN event e USING (event_id)
WHERE a.alert_id = (SELECT min(alert_id) FROM alert WHERE rule_id = 'PAID_BEFORE_RECEIPT')
ORDER BY e.event_seq;
