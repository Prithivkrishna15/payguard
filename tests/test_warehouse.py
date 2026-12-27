"""Data tests on the real warehouse. Skipped where it has not been built."""

import duckdb
import pytest
from conftest import derive

from p2p.paths import WAREHOUSE

pytestmark = pytest.mark.skipif(not WAREHOUSE.exists(), reason="run python -m p2p.load first")

# Each query lists offending rows, so an empty result means the check passes.
MUST_BE_EMPTY = {
    "alert_event points to a real event of the same item":
        "SELECT * FROM alert_event a LEFT JOIN event e USING (event_id) "
        "WHERE e.event_id IS NULL OR e.item_key <> a.item_key",
    "every alert has a trigger":
        "SELECT * FROM alert WHERE triggers = 0 OR detected_at IS NULL",
    "every link belongs to an alert":
        "SELECT * FROM alert_event ANTI JOIN alert USING (rule_id, item_key)",
    "alert ids are unique":
        "SELECT alert_id FROM alert GROUP BY 1 HAVING count(*) > 1",
    "event ids are unique":
        "SELECT event_id FROM event GROUP BY 1 HAVING count(*) > 1",
    "receipt rules stay within three-way policies":
        "SELECT * FROM alert JOIN purchase_item USING (item_key) "
        "WHERE rule_id LIKE '%BEFORE_RECEIPT' AND item_category NOT LIKE '3-way%'",
    "no raw event is lost without a reason":
        "SELECT 1 WHERE (SELECT count(*) FROM purchase_event) <> "
        "(SELECT count(*) FROM event) + (SELECT count(*) FROM excluded_event WHERE reason IS NOT NULL)",
    "one feature row and one outcome row per case":
        "SELECT * FROM review_case c LEFT JOIN feature f USING (timing, item_key) "
        "LEFT JOIN outcome o USING (timing, item_key) WHERE f.item_key IS NULL OR o.item_key IS NULL",
    "no duplicate features":
        "SELECT timing, item_key FROM feature GROUP BY ALL HAVING count(*) > 1",
}


@pytest.fixture(scope="module")
def con():
    with duckdb.connect(str(WAREHOUSE), read_only=True) as c:
        yield c


@pytest.mark.parametrize("name", MUST_BE_EMPTY)
def test_data(con, name):
    assert con.execute(MUST_BE_EMPTY[name]).fetchmany(5) == []


def test_real_features_do_not_use_the_future():
    cutoff = "2018-07-01 00:00:00+00"
    past = duckdb.connect()
    past.execute(f"ATTACH '{WAREHOUSE.as_posix()}' AS full_log (READ_ONLY)")
    past.execute("SET TimeZone = 'UTC'")
    past.execute("CREATE TABLE purchase_item AS FROM full_log.purchase_item")
    past.execute("CREATE TABLE purchase_event AS FROM full_log.purchase_event WHERE event_ts <= ?::TIMESTAMPTZ", [cutoff])
    derive(past)
    mine = "SELECT * FROM feature WHERE decision_at <= $1::TIMESTAMPTZ"
    full = "SELECT * FROM full_log.feature WHERE decision_at <= $1::TIMESTAMPTZ"
    assert past.execute(f"SELECT count(*) FROM ({full})", [cutoff]).fetchone()[0] > 100_000
    for a, b in ((mine, full), (full, mine)):
        assert past.execute(f"SELECT count(*) FROM (({a}) EXCEPT ALL ({b}))", [cutoff]).fetchone() == (0,)
