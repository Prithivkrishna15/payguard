"""Helpers to build a tiny made-up warehouse from a list of events."""

import duckdb
import pytest

from p2p import load

POLICY = {
    "before": "3-way match, invoice before GR",
    "after": "3-way match, invoice after GR",
    "two_way": "2-way match",
    "consignment": "Consignment",
}


def derive(con):
    con.execute("SET TimeZone = 'UTC'")
    for step in load.DERIVED:
        load.run_sql(con, step)
    return con


@pytest.fixture
def build():
    """build({"item": [(activity, "2018-03-01 09:00", user), ...]}, policy="before")"""

    def _build(cases, policy="before", vendor="v1"):
        con = duckdb.connect()
        con.execute("SET TimeZone = 'UTC'")
        load.run_sql(con, "01_schema")
        for key, events in cases.items():
            con.execute(
                "INSERT INTO purchase_item VALUES (?, ?, '1', ?, 'n', 'c', 's', 'd', 'p', 't', ?, 'a', 'b', 'x', false, true)",
                [key, f"po-{key}", vendor, POLICY[policy]],
            )
            for seq, (activity, ts, user) in enumerate(sorted(events, key=lambda e: e[1]), start=1):
                con.execute(
                    "INSERT INTO purchase_event VALUES (?, ?, ?, ?::TIMESTAMPTZ, ?, ?, 100)",
                    [key, seq, activity, ts + "+00", user, user],
                )
        return derive(con)

    return _build
