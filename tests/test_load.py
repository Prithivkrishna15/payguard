"""Loader tests on a tiny made-up log. No real company data is used here."""

import gzip

import duckdb
import pytest

from p2p import load, xes

ITEM = {name: "x" for name in xes.ITEM_FIELDS} | {
    "GR-Based Inv. Verif.": "true",
    "Goods Receipt": "true",
}


def event(activity="Create Purchase Order Item", ts="2018-01-02T12:53:00.000Z", **extra):
    base = {
        "concept:name": activity,
        "time:timestamp": ts,
        "User": "user_000",
        "org:resource": "user_000",
        "Cumulative net worth (EUR)": "298.0",
    }
    return {k: v for k, v in (base | extra).items() if v is not None}


def write_log(path, cases):
    def attrs(values):
        return "".join(f'<string key="{k}" value="{v}"/>' for k, v in values.items())

    body = "".join(
        f"<trace>{attrs(item)}{''.join(f'<event>{attrs(e)}</event>' for e in events)}</trace>"
        for item, events in cases
    )
    path.write_text(f'<log xmlns="http://www.xes-standard.org/">{body}</log>', encoding="utf-8")
    return path


def case(key, events, **extra):
    return ITEM | {"concept:name": key, "Purchasing Document": key} | extra, events


def rows(warehouse, sql):
    with duckdb.connect(str(warehouse), read_only=True) as con:
        con.execute("SET TimeZone = 'UTC'")
        return con.execute(sql).fetchall()


@pytest.fixture
def warehouse(tmp_path):
    return tmp_path / "out" / "p2p.duckdb"


def test_loads_rows_types_and_source_order(tmp_path, warehouse):
    log = write_log(
        tmp_path / "log.xes",
        [case("a", [event(), event("Clear Invoice")]), case("b", [event()], Vendor="v, &quot;1&quot;")],
    )
    load.build(log, warehouse, None, None)
    assert rows(warehouse, "SELECT item_key, event_seq, activity FROM purchase_event ORDER BY ALL") == [
        ("a", 1, "Create Purchase Order Item"),
        ("a", 2, "Clear Invoice"),
        ("b", 1, "Create Purchase Order Item"),
    ]
    assert rows(warehouse, "SELECT vendor_id, goods_receipt_required FROM purchase_item ORDER BY item_key") == [
        ("x", True),
        ('v, "1"', True),
    ]
    assert rows(warehouse, "SELECT event_ts::VARCHAR FROM purchase_event LIMIT 1") == [("2018-01-02 12:53:00+00",)]


def test_rerun_does_not_duplicate(tmp_path, warehouse):
    log = write_log(tmp_path / "log.xes", [case("a", [event()])])
    load.build(log, warehouse, None, None)
    load.build(log, warehouse, None, None)
    assert rows(warehouse, "SELECT count(*) FROM purchase_event") == [(1,)]


@pytest.mark.parametrize(
    "cases, error",
    [
        ([case("a", [event(**{"New Field": "1"})])], xes.SchemaError),
        ([case("a", [event(**{"User": None})])], xes.SchemaError),
        ([case("a", [event()]), case("a", [event()])], duckdb.ConstraintException),
        ([case("a", [event(ts="not a date")])], duckdb.Error),
        ([case("a", [])], load.CheckFailed),
    ],
    ids=["unknown-field", "missing-field", "duplicate-item", "bad-timestamp", "item-without-events"],
)
def test_bad_data_never_replaces_a_good_warehouse(tmp_path, warehouse, cases, error):
    load.build(write_log(tmp_path / "good.xes", [case("good", [event()])]), warehouse, None, None)
    with pytest.raises(error):
        load.build(write_log(tmp_path / "bad.xes", cases), warehouse, None, None)
    assert rows(warehouse, "SELECT item_key FROM purchase_item") == [("good",)]
    assert [p.name for p in warehouse.parent.iterdir()] == ["p2p.duckdb"]


def test_wrong_checksum_and_wrong_counts_are_rejected(tmp_path, warehouse):
    log = write_log(tmp_path / "log.xes", [case("a", [event()])])
    with pytest.raises(load.CheckFailed, match="checksum"):
        load.build(log, warehouse, "0" * 32, None)
    with pytest.raises(load.CheckFailed, match="published"):
        load.build(log, warehouse, None, load.PUBLISHED)
    assert not warehouse.exists()


def test_compressed_log_loads_with_the_same_checksum(tmp_path, warehouse):
    log = write_log(tmp_path / "log.xes", [case("a", [event()])])
    packed = tmp_path / "log.xes.gz"
    packed.write_bytes(gzip.compress(log.read_bytes()))
    load.build(packed, warehouse, load.md5(log), None)
    assert rows(warehouse, "SELECT count(*) FROM purchase_event") == [(1,)]
