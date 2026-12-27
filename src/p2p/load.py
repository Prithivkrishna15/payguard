"""Build the warehouse: checksum -> parse -> load -> check -> derive -> publish.

The database is built under a temporary name and swapped in only if every check
passes, so a crash or bad file never replaces a good warehouse. Re-running gives
the same result.
"""

import argparse
import hashlib
import os
import tempfile
from pathlib import Path

import duckdb

from p2p import xes
from p2p.paths import ROOT, WAREHOUSE

SOURCE = ROOT / "data/raw/bpic2019/log_IEEE.xes.gz"

# Published by the data provider; a mismatch means the wrong or a damaged file.
SOURCE_MD5 = "4eb909242351193a61e1c15b9c3cc814"
PUBLISHED = {"items": 251_734, "events": 1_595_923, "documents": 76_349, "activities": 42}

DERIVED = ("02_model", "03_controls", "04_features")


class CheckFailed(RuntimeError):
    """The loaded data did not pass its checks; nothing was published."""


def md5(path: Path) -> str:
    """Checksum of the log itself, whether or not the file is compressed."""
    with xes.open_log(path) as f:
        return hashlib.file_digest(f, "md5").hexdigest()


def run_sql(con, step: str) -> None:
    con.execute((ROOT / f"sql/build/{step}.sql").read_text(encoding="utf-8"))


def _checks(con, items_read: int, events_read: int, published: dict | None) -> None:
    def one(sql: str) -> int:
        return con.execute(sql).fetchone()[0]

    found = {
        "items": one("SELECT count(*) FROM purchase_item"),
        "events": one("SELECT count(*) FROM purchase_event"),
        "documents": one("SELECT count(DISTINCT po_id) FROM purchase_item"),
        "activities": one("SELECT count(DISTINCT activity) FROM purchase_event"),
    }
    problems = []
    if (found["items"], found["events"]) != (items_read, events_read):
        problems.append(f"rows lost between file and database: {found}")
    if published and found != published:
        problems.append(f"found {found}, provider published {published}")
    orphans = one("SELECT count(*) FROM purchase_event ANTI JOIN purchase_item USING (item_key)")
    if orphans:
        problems.append(f"{orphans} events without an item")
    empty = one("SELECT count(*) FROM purchase_item ANTI JOIN purchase_event USING (item_key)")
    if empty:
        problems.append(f"{empty} items without events")
    if problems:
        raise CheckFailed("; ".join(problems))


def build(source: Path, warehouse: Path, expected_md5: str | None, published: dict | None) -> None:
    digest = md5(source)
    if expected_md5 and digest != expected_md5:
        raise CheckFailed(f"checksum {digest} does not match {expected_md5}")

    warehouse.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=warehouse.parent) as tmp:
        items_csv, events_csv = Path(tmp, "items.csv"), Path(tmp, "events.csv")
        items_read, events_read = xes.to_csv(source, items_csv, events_csv)

        staged = Path(tmp, "staged.duckdb")
        with duckdb.connect(str(staged)) as con:
            con.execute("SET TimeZone = 'UTC'")
            run_sql(con, "01_schema")
            for table, path in (("purchase_item", items_csv), ("purchase_event", events_csv)):
                con.execute(
                    f"INSERT INTO {table} BY NAME "
                    "SELECT * FROM read_csv(?, header = true, all_varchar = true)",
                    [str(path)],
                )
            con.execute(
                "INSERT INTO load_audit VALUES (?, ?, now(), ?, ?)",
                [source.name, digest, items_read, events_read],
            )
            _checks(con, items_read, events_read, published)
            for step in DERIVED:
                run_sql(con, step)
        os.replace(staged, warehouse)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--warehouse", type=Path, default=WAREHOUSE)
    args = parser.parse_args()
    build(args.source, args.warehouse, SOURCE_MD5, PUBLISHED)
    print(f"Loaded and checked: {args.warehouse}")


if __name__ == "__main__":
    main()
