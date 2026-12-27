"""The comparison itself has to be right, whatever the model does."""

import numpy as np
import pandas as pd
import pytest

from p2p import model


def cases():
    return pd.DataFrame({
        "day": pd.to_datetime(["2018-09-03"] * 4 + ["2018-09-04"]),
        "y": [1, 0, 1, 0, 1],
        "order_value": [10.0, 500.0, 90.0, 5.0, 100.0],
    })


def test_capacity_is_applied_per_day():
    df = cases()
    table, _ = model.compare(df, {"value": df["order_value"].to_numpy(), "random": None}, capacity=2)
    # Day 1 reviews 500 (fine) and 90 (problem); day 2 reviews its only case.
    assert table.loc["value"].tolist() == pytest.approx([2 / 3, 2 / 3, 190 / 200])
    # Random order reviews half of day 1 on average.
    assert table.loc["random"].tolist() == pytest.approx([2 / 3, 2 / 3, 150 / 200])


def test_bootstrap_of_identical_rankings_is_zero():
    df = cases()
    r = df["order_value"].to_numpy()
    _, parts = model.compare(df, {"a": r, "b": r}, capacity=2)
    assert model.bootstrap_gap(parts, "a", "b", "value", rounds=50) == (0.0, 0.0)


@pytest.mark.parametrize("train, later", [("choose_train", "choose_valid"), ("choose_valid", "test"), ("final_train", "test")])
def test_every_training_outcome_is_known_before_scoring_starts(train, later):
    known = pd.Timestamp(model.PERIODS[train][1]) + pd.Timedelta(days=60)
    assert known <= pd.Timestamp(model.PERIODS[later][0])


def test_features_exclude_outcome_ids_and_late_vendor_dates():
    used = set(model.CATEGORIES + model.NUMBERS)
    assert not used & {"y", "item_key", "vendor_id", "decision_at", "ordered_at", "first_vendor_invoice_at"}
    assert np.unique(model.NUMBERS).size == len(model.NUMBERS)
