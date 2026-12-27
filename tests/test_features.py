"""Features may use the past only; outcomes need 60 full days of follow-up."""

import random

import pytest

FEATURES = "SELECT * FROM feature WHERE decision_at <= ?::TIMESTAMPTZ ORDER BY timing, item_key"


def random_cases(seed):
    rng = random.Random(seed)

    def ts():
        return f"2018-{rng.randint(1, 8):02}-{rng.randint(1, 28):02} {rng.randint(8, 17):02}:00"

    activities = [
        "Record Goods Receipt", "Record Invoice Receipt", "Remove Payment Block", "Change Price",
        "Change Quantity", "Receive Order Confirmation", "Vendor creates invoice",
    ]
    return {
        f"i{n}": [("Create Purchase Order Item", "2018-01-01 08:00", f"user_{n % 3}")]
        + [(rng.choice(activities), ts(), f"user_{rng.randint(1, 4)}") for _ in range(8)]
        for n in range(40)
    }


@pytest.mark.parametrize("seed", range(3))
def test_deleting_the_future_does_not_change_any_feature(build, seed):
    cutoff = "2018-05-01 00:00"
    cases = random_cases(seed)
    past = {k: [e for e in events if e[1] <= cutoff] for k, events in cases.items()}
    full = build(cases).execute(FEATURES, [cutoff + "+00"]).fetchall()
    assert len(full) > 10
    assert full == build(past).execute(FEATURES, [cutoff + "+00"]).fetchall()


def outcome(con, timing="receipt"):
    return con.execute("SELECT needed_manual_unblock FROM outcome WHERE timing = ?", [timing]).fetchall()


@pytest.mark.parametrize(
    "received, unblocked, user, expected",
    [
        ("2018-03-05 09:00", "2018-04-01 09:00", "user_5", 1),
        ("2018-03-05 09:00", "2018-04-01 09:00", "batch_1", 0),
        ("2018-03-05 09:00", "2018-05-05 09:00", "user_5", 0),
        ("2018-11-19 00:00", "2018-11-20 09:00", "user_5", 1),
        ("2018-11-19 00:01", "2018-11-20 09:00", "user_5", None),
    ],
    ids=["by-person", "by-system", "after-61-days", "last-usable-moment", "follow-up-too-short"],
)
def test_outcome(build, received, unblocked, user, expected):
    con = build({"i": [
        ("Create Purchase Order Item", "2018-03-01 09:00", "user_1"),
        ("Record Goods Receipt", received, "user_2"),
        ("Remove Payment Block", unblocked, user),
    ]})
    assert outcome(con) == [(expected,)]


def test_invoiced_items_are_not_receipt_cases(build):
    con = build({"i": [
        ("Create Purchase Order Item", "2018-03-01 09:00", "user_1"),
        ("Record Invoice Receipt", "2018-03-02 09:00", "user_3"),
        ("Record Goods Receipt", "2018-03-05 09:00", "user_2"),
    ]})
    assert con.execute("SELECT * FROM review_case").fetchall() == []
