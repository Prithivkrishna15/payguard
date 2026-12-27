"""Each rule must fire on a clear breach and stay silent on the closest legitimate case."""

import pytest

ORDER = ("Create Purchase Order Item", "2018-03-01 09:00", "user_1")
RECEIPT = ("Record Goods Receipt", "2018-03-05 09:00", "user_2")
INVOICE = ("Record Invoice Receipt", "2018-03-06 09:00", "user_3")
CLEAR = ("Clear Invoice", "2018-03-20 09:00", "user_4")
NORMAL = [ORDER, RECEIPT, INVOICE, CLEAR]


def at(event, ts=None, user=None):
    return event[0], ts or event[1], user or event[2]


def fired(con):
    return {r[0] for r in con.execute("SELECT rule_id FROM alert").fetchall()}


BREACHES = {
    "PAID_BEFORE_RECEIPT": [ORDER, INVOICE, at(CLEAR, "2018-03-04 09:00"), at(INVOICE, "2018-03-03 09:00"), RECEIPT],
    "UNBLOCKED_BEFORE_RECEIPT": [*NORMAL, ("Remove Payment Block", "2018-03-04 09:00", "user_5")],
    "EXTRA_CLEARING": [*NORMAL, at(CLEAR, "2018-03-21 09:00")],
    "ACTIVITY_AFTER_DELETION": [*NORMAL, ("Delete Purchase Order Item", "2018-03-10 09:00", "user_1")],
    "SAME_PERSON_INVOICE_UNBLOCK": [*NORMAL, ("Remove Payment Block", "2018-03-08 09:00", "user_3")],
    "SAME_PERSON_ORDER_RECEIPT": [ORDER, at(RECEIPT, user="user_1"), INVOICE, CLEAR],
    "PRICE_CHANGED_AFTER_INVOICE": [*NORMAL, ("Change Price", "2018-03-07 09:00", "user_1")],
    "ORDER_AFTER_INVOICE": [*NORMAL, ("Vendor creates invoice", "2018-02-28 22:59", "NONE")],
}

LEGITIMATE = {
    "normal order": NORMAL,
    "receipt and clearing at the same time": [ORDER, INVOICE, at(CLEAR, RECEIPT[1]), RECEIPT, at(INVOICE, "2018-03-02 09:00")],
    "block removed by another person after receipt": [*NORMAL, ("Remove Payment Block", "2018-03-08 09:00", "user_9")],
    "cancelled, re-entered and cleared": [
        *NORMAL, ("Cancel Invoice Receipt", "2018-03-21 09:00", "user_3"),
        at(INVOICE, "2018-03-22 09:00"), at(CLEAR, "2018-03-23 09:00"), at(CLEAR, "2018-03-24 09:00"),
    ],
    "deleted, reactivated, then paid": [
        *NORMAL, ("Delete Purchase Order Item", "2018-03-10 09:00", "user_1"),
        ("Reactivate Purchase Order Item", "2018-03-11 09:00", "user_1"),
    ],
    "batch job created and received": [at(ORDER, user="batch_1"), at(RECEIPT, user="batch_1"), INVOICE, CLEAR],
    "price changed before invoice": [*NORMAL, ("Change Price", "2018-03-02 09:00", "user_1")],
    "invoice dated the same day as the order": [*NORMAL, ("Vendor creates invoice", "2018-03-01 00:00", "NONE")],
    "invoice with an impossible date": [*NORMAL, ("Vendor creates invoice", "1948-01-26 22:59", "NONE")],
}


@pytest.mark.parametrize("rule", BREACHES)
def test_rule_fires_only_for_its_own_breach(build, rule):
    assert fired(build({"i": BREACHES[rule]})) == {rule}


@pytest.mark.parametrize("name", LEGITIMATE)
def test_legitimate_case_raises_no_alert(build, name):
    assert fired(build({"i": LEGITIMATE[name]})) == set()


def test_receipt_rules_do_not_apply_where_no_receipt_is_required(build):
    assert fired(build({"i": [ORDER, INVOICE, CLEAR]}, policy="two_way")) == set()


def test_every_rule_is_covered(build):
    rules = {r[0] for r in build({"i": NORMAL}).execute("SELECT rule_id FROM control_rule").fetchall()}
    assert rules == set(BREACHES)


def test_alert_links_to_the_exact_events(build):
    con = build({"i": BREACHES["SAME_PERSON_ORDER_RECEIPT"]})
    assert con.execute(
        "SELECT role, activity FROM alert_event JOIN event USING (event_id) ORDER BY event_seq"
    ).fetchall() == [("evidence", "Create Purchase Order Item"), ("trigger", "Record Goods Receipt")]
