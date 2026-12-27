"""Publish daily queues from the warehouse to PostgreSQL.

Safe to repeat: a day that is already published is left exactly as it is, so
reviewers' work is never overwritten. Everything is written in one transaction.
"""

import argparse

import duckdb
import psycopg

from p2p import db, priority
from p2p.paths import WAREHOUSE


def publish(con: psycopg.Connection, rows: dict[str, list[tuple]]) -> int:
    """Write queues that are not there yet; return how many days were added."""
    with con.transaction(), con.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(727402)")
        cur.execute(
            "INSERT INTO ranking_policy VALUES (%(version)s, %(description)s, %(capacity)s) ON CONFLICT DO NOTHING",
            priority.POLICY,
        )
        done = {r[0] for r in cur.execute("SELECT day FROM queue_day")}
        days = [d for d in rows["days"] if d[0] not in done]
        if not days:
            return 0
        new = {d[0] for d in days}
        cur.executemany(
            "INSERT INTO queue_day (day, candidates, expected_share, policy_version) VALUES (%s, %s, %s, %s)",
            [(*d, priority.POLICY["version"]) for d in days],
        )
        with cur.copy(
            "COPY review_case (day, lane, rank, item_key, as_of, priority, order_value, item, reason, actual) FROM STDIN"
        ) as copy:
            for case in rows["cases"]:
                if case[0] in new:
                    copy.write_row(case)
        for table, records in (("item_event", rows["events"]), ("item_alert", rows["alerts"])):
            cur.execute(f"CREATE TEMP TABLE incoming (LIKE {table}) ON COMMIT DROP")
            with cur.copy("COPY incoming FROM STDIN") as copy:
                for record in records:
                    copy.write_row(record)
            cur.execute(f"INSERT INTO {table} SELECT * FROM incoming ON CONFLICT DO NOTHING")
            cur.execute("DROP TABLE incoming")
        cur.execute(
            "INSERT INTO audit_log (actor, action, detail, request_id) "
            "VALUES ('system', 'queue published', jsonb_build_object('first', %s::text, 'last', %s::text, 'days', %s::int), 'publish')",
            (str(min(new)), str(max(new)), len(new)),
        )
        return len(new)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2018-09-01")
    parser.add_argument("--end", default="2018-11-18")
    args = parser.parse_args()
    with duckdb.connect(str(WAREHOUSE), read_only=True) as warehouse:
        rows = priority.build(warehouse, args.start, args.end)
    url = db.owner_dsn()
    db.migrate(url)
    with psycopg.connect(url) as con:
        added = publish(con, rows)
    print(f"Published {added} new days ({len(rows['days']) - added} were already there)")


if __name__ == "__main__":
    main()
