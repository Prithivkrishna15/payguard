"""Predict which received items will need a manual payment unblock, and compare
review queues at a fixed daily capacity.

Protocol, fixed before any test result was seen:
  1. Choose the model on June, trained on January to March.
  2. Refit it on January to 2 July. Every training outcome is known by 1 September.
  3. Score 1 September to 18 November once, against simple sorting.
Main measure: share of at-risk order value found in the 50 daily reviews.
"""


import duckdb
import numpy as np
import pandas as pd
from sklearn.compose import make_column_transformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, OrdinalEncoder, StandardScaler

from p2p.paths import ROOT, WAREHOUSE

CAPACITY = 50
SEED = 7
PERIODS = {
    "choose_train": ("2018-01-01", "2018-04-02"),
    "choose_valid": ("2018-06-01", "2018-07-03"),
    "final_train": ("2018-01-01", "2018-07-03"),
    "test": ("2018-09-01", "2018-11-19"),
}
CATEGORIES = ["item_category", "item_type", "document_type", "spend_class", "spend_area", "sub_spend_area"]
NUMBERS = [
    "log_value", "days_since_order", "weekday", "price_changes", "quantity_changes", "confirmations",
    "requisitions", "receipts_so_far", "receipt_by_system", "items_on_order",
    "vendor_receipts", "vendor_rate", "area_rate", "buyer_receipts", "buyer_rate",
]


def load_cases(timing: str) -> pd.DataFrame:
    with duckdb.connect(str(WAREHOUSE), read_only=True) as con:
        con.execute("SET TimeZone = 'UTC'")
        df = con.execute(
            "SELECT f.*, o.needed_manual_unblock AS y FROM feature f JOIN outcome o USING (timing, item_key) "
            "WHERE timing = ? AND o.needed_manual_unblock IS NOT NULL ORDER BY decision_at, item_key",
            [timing],
        ).df()
    df["decision_at"] = df["decision_at"].dt.tz_localize(None)
    df["day"] = df["decision_at"].dt.normalize()
    df["log_value"] = np.log1p(df["order_value"])
    # Smooth towards 10% so a vendor with two past receipts is not scored 0% or 100%.
    for who in ("vendor", "area", "buyer"):
        df[f"{who}_rate"] = (df[f"{who}_unblocks"] + 2) / (df[f"{who}_receipts"] + 20)
    df[CATEGORIES] = df[CATEGORIES].fillna("missing").astype(str)
    return df


def period(df: pd.DataFrame, name: str) -> pd.DataFrame:
    start, end = PERIODS[name]
    return df[(df["decision_at"] >= start) & (df["decision_at"] < end)]


def make_model(kind: str, numbers: list[str]):
    if kind == "logistic":
        return make_pipeline(
            make_column_transformer(
                (OneHotEncoder(handle_unknown="infrequent_if_exist", min_frequency=100), CATEGORIES),
                (StandardScaler(), numbers),
            ),
            LogisticRegression(max_iter=1000),
        )
    encode = OrdinalEncoder(handle_unknown="use_encoded_value", unknown_value=-1, min_frequency=50)
    return make_pipeline(
        make_column_transformer((encode, CATEGORIES), ("passthrough", numbers)),
        HistGradientBoostingClassifier(
            learning_rate=0.05, max_iter=200, min_samples_leaf=200, l2_regularization=1.0,
            categorical_features=list(range(len(CATEGORIES))), random_state=SEED,
        ),
    )


def fit_predict(kind, train, score, numbers=NUMBERS) -> np.ndarray:
    columns = CATEGORIES + numbers
    return make_model(kind, numbers).fit(train[columns], train["y"]).predict_proba(score[columns])[:, 1]


def daily_results(df: pd.DataFrame, ranking: np.ndarray | None, capacity: int = CAPACITY) -> pd.DataFrame:
    """Per day: reviews, problems and at-risk value found. ranking=None is random order (expected value)."""
    work = pd.DataFrame({
        "day": df["day"].to_numpy(), "y": df["y"].to_numpy(),
        "risk_value": (df["y"] * df["order_value"]).to_numpy(),
    })
    if ranking is None:
        g = work.groupby("day")
        share = np.minimum(capacity / g.size(), 1.0)
        return pd.DataFrame({
            "reviews": share * g.size(), "found": share * g["y"].sum(), "value": share * g["risk_value"].sum(),
        })
    work["ranking"] = ranking
    top = work.sort_values("ranking", ascending=False, kind="stable").groupby("day").head(capacity)
    return top.groupby("day").agg(reviews=("y", "size"), found=("y", "sum"), value=("risk_value", "sum"))


def compare(df: pd.DataFrame, rankings: dict, capacity: int = CAPACITY) -> tuple[pd.DataFrame, dict]:
    totals = df.assign(v=df["y"] * df["order_value"]).groupby("day").agg(y=("y", "sum"), v=("v", "sum"))
    daily = {name: daily_results(df, r, capacity).reindex(totals.index) for name, r in rankings.items()}
    table = pd.DataFrame({
        name: {
            "precision": d["found"].sum() / d["reviews"].sum(),
            "problems_found": d["found"].sum() / totals["y"].sum(),
            "value_found": d["value"].sum() / totals["v"].sum(),
        } for name, d in daily.items()
    }).T
    return table, {"daily": daily, "totals": totals}


def bootstrap_gap(parts: dict, a: str, b: str, column: str, rounds: int = 2000) -> tuple[float, float]:
    """95% interval for (a - b), resampling whole days because cases within a day are related."""
    rng = np.random.default_rng(SEED)
    total = parts["totals"]["v" if column == "value" else "y"].to_numpy()
    gap = (parts["daily"][a][column] - parts["daily"][b][column]).to_numpy()
    pick = rng.integers(0, len(total), (rounds, len(total)))
    low, high = np.percentile(gap[pick].sum(1) / total[pick].sum(1), [2.5, 97.5])
    return float(low), float(high)


def rankings_for(df: pd.DataFrame, p: np.ndarray) -> dict:
    value, vendor = df["order_value"].to_numpy(), df["vendor_rate"].to_numpy()
    return {
        "Random order": None,
        "Oldest order first": -df["ordered_at"].astype("int64").to_numpy(),
        "Largest value first": value,
        "Vendor history": vendor,
        "Vendor history x value": vendor * value,
        "Model": p,
        "Model x value": p * value,
    }


def scores(y, p) -> dict:
    return {
        "average_precision": average_precision_score(y, p), "roc_auc": roc_auc_score(y, p),
        "brier": brier_score_loss(y, p), "brier_constant": float(np.mean(y) * (1 - np.mean(y))),
        "actual_rate": float(np.mean(y)), "predicted_rate": float(np.mean(p)),
    }


def run() -> dict:
    out: dict = {"capacity": CAPACITY, "periods": PERIODS}
    df = load_cases("receipt")
    train, valid = period(df, "choose_train"), period(df, "choose_valid")
    choice = {k: scores(valid["y"], fit_predict(k, train, valid)) for k in ("logistic", "boosted")}
    kind = max(choice, key=lambda k: choice[k]["average_precision"])
    out["choice"], out["chosen"] = choice, kind
    june, _ = compare(valid, rankings_for(valid, fit_predict(kind, train, valid)))
    out["june_queues"] = june.to_dict("index")

    train, test = period(df, "final_train"), period(df, "test")
    p = fit_predict(kind, train, test)
    out["sizes"] = {"train": len(train), "test": len(test), "test_days": int(test["day"].nunique())}
    out["test"] = scores(test["y"], p)
    table, parts = compare(test, rankings_for(test, p))
    out["queues"] = table.to_dict("index")
    out["gaps"] = {
        f"{a} vs {b} ({c})": bootstrap_gap(parts, a, b, c) for a, b, c in [
            ("Model x value", "Largest value first", "value"),
            ("Model x value", "Vendor history x value", "value"),
            ("Vendor history x value", "Largest value first", "value"),
            ("Model", "Vendor history", "found"),
        ]
    }
    # Checks added after the first test run; they change no model or ranking.
    out["capacities"] = {
        c: compare(test, rankings_for(test, p), c)[0]["value_found"].to_dict() for c in (25, 50, 100)
    }
    risk = (test["y"] * test["order_value"]).sort_values(ascending=False)
    out["value_concentration"] = {
        "problem_items": int(test["y"].sum()),
        "share_of_top_10": float(risk.head(10).sum() / risk.sum()),
        "share_of_top_100": float(risk.head(100).sum() / risk.sum()),
    }
    bins = pd.qcut(p, 10, duplicates="drop")
    out["calibration"] = (
        pd.DataFrame({"p": p, "y": test["y"].to_numpy()}).groupby(bins, observed=True)
        .agg(items=("y", "size"), predicted=("p", "mean"), actual=("y", "mean")).to_dict("records")
    )
    out["months"] = {}
    for month, part in test.assign(p=p).groupby(test["decision_at"].dt.strftime("%Y-%m")):
        t, _ = compare(part, rankings_for(part, part["p"].to_numpy()))
        out["months"][month] = {"items": len(part), **scores(part["y"], part["p"]),
                                "value_found": t["value_found"].to_dict()}
    new = test.assign(p=p)[~test["vendor_id"].isin(train["vendor_id"])]
    out["new_vendors"] = {"items": len(new), "vendors": int(new["vendor_id"].nunique()), **scores(new["y"], new["p"])}

    # The order value is the final one, stamped backwards. Does the model lean on it?
    no_value = [c for c in NUMBERS if c != "log_value"]
    out["without_value_feature"] = scores(test["y"], fit_predict(kind, train, test, no_value))

    late = load_cases("invoice")
    late_train, late_test = period(late, "final_train"), period(late, "test")
    late_p = fit_predict(kind, late_train, late_test)
    out["at_invoice"] = {"items": len(late_test), **scores(late_test["y"], late_p)}
    return out


def as_table(rows: dict, first: str) -> str:
    frame = pd.DataFrame(rows).T
    lines = [[first, *frame.columns], ["---"] * (len(frame.columns) + 1)]
    for name, row in frame.iterrows():
        lines.append([name, *(f"{v:,.0f}" if v == int(v) and v > 1 else f"{v:.3f}" for v in row)])
    return "\n".join("| " + " | ".join(map(str, line)) + " |" for line in lines)


def report(r: dict) -> str:
    months = {m: {k: v for k, v in d.items() if k != "value_found"} for m, d in r["months"].items()}
    sections = {
        "Model choice on June": as_table(r["choice"], "model"),
        "Queues on June": as_table(r["june_queues"], "ranking"),
        "Sample sizes": as_table({"count": r["sizes"]}, ""),
        "Model quality on the test months": as_table({
            "main model": r["test"], "without order value": r["without_value_feature"],
            "vendors never seen in training": {k: r["new_vendors"][k] for k in r["test"]},
            "predicting at invoice instead": {k: r["at_invoice"][k] for k in r["test"]},
        }, "case"),
        f"Queues on the test months ({r['capacity']} reviews a day)": as_table(r["queues"], "ranking"),
        "Differences with 95% intervals": as_table(
            {k: {"low": v[0], "high": v[1]} for k, v in r["gaps"].items()}, "comparison"),
        "At-risk value found by review capacity": as_table(r["capacities"], "reviews a day"),
        "At-risk value found by month": as_table({m: d["value_found"] for m, d in r["months"].items()}, "month"),
        "Model quality by month": as_table(months, "month"),
        "Predicted against actual rate, by tenth": as_table(dict(enumerate(r["calibration"], 1)), "tenth"),
        "How concentrated is at-risk value": as_table({"test": r["value_concentration"]}, ""),
    }
    head = "# Model results\n\nGenerated by `python -m p2p.model`. Do not edit by hand.\n"
    return head + "".join(f"\n## {title}\n\n{body}\n" for title, body in sections.items())


if __name__ == "__main__":
    path = ROOT / "docs/model-results.md"
    path.write_text(report(run()), encoding="utf-8")
    print(f"Wrote {path}")
