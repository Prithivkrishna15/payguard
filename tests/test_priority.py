"""The engine must rank exactly as tested, and never reveal the future."""

import duckdb
import pytest

from p2p import model, priority
from p2p.paths import WAREHOUSE

pytestmark = pytest.mark.skipif(not WAREHOUSE.exists(), reason="run python -m p2p.load first")


@pytest.fixture(scope="module")
def rows():
    with duckdb.connect(str(WAREHOUSE), read_only=True) as con:
        return priority.build(con, "2018-09-01", "2018-11-18")


def test_engine_reproduces_the_evaluated_ranking(rows):
    test = model.period(model.load_cases("receipt"), "test")
    ranking = (test["vendor_rate"] * test["order_value"]).to_numpy()
    expected = (
        test.assign(r=ranking).sort_values("r", ascending=False, kind="stable").groupby("day").head(priority.CAPACITY)
    )
    queued = {(str(c[0]), c[3]) for c in rows["cases"] if c[1] == "risk"}
    assert queued == set(zip(expected["day"].dt.strftime("%Y-%m-%d"), expected["item_key"], strict=True))
    at_risk = test["y"] * test["order_value"]
    found = at_risk[[(d, k) in queued for d, k in zip(test["day"].dt.strftime("%Y-%m-%d"), test["item_key"], strict=True)]]
    assert found.sum() / at_risk.sum() == pytest.approx(0.731, abs=0.001)


def test_vendor_invoice_dates_are_hidden_until_recorded(rows):
    vendor = [e for e in rows["events"] if e[3] == "Vendor creates invoice"]
    assert len(vendor) > 1000
    assert all(e[5] is None or e[5] >= e[4] for e in vendor)
    recorded = {(e[1], e[4]) for e in rows["events"] if e[3] not in ("Vendor creates invoice", "Vendor creates debit memo")}
    assert all(e[5] is None or (e[1], e[5]) in recorded for e in vendor)


def test_every_control_case_has_a_high_alert_known_that_day(rows):
    high = {(a[1], a[5].strftime("%Y-%m-%d")) for a in rows["alerts"] if a[2] == "high"}
    control = {(c[3], str(c[0])) for c in rows["cases"] if c[1] == "control"}
    assert control and control <= high


def test_capacity_changes_the_risk_lane_only():
    with duckdb.connect(str(WAREHOUSE), read_only=True) as con:
        small = priority.build(con, "2018-09-03", "2018-09-03", capacity=10)
    assert sum(c[1] == "risk" for c in small["cases"]) == 10
