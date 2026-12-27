"""Stream an XES event log to two CSV files without loading it into memory.

The parser is strict: an attribute it does not know about, or a missing required
one, stops the load. A silent schema change is worse than a failed job.
"""

import csv
import gzip
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO
from xml.etree.ElementTree import iterparse

# XES attribute name -> column name
ITEM_FIELDS = {
    "concept:name": "item_key",
    "Purchasing Document": "po_id",
    "Item": "item_no",
    "Vendor": "vendor_id",
    "Name": "vendor_name",
    "Company": "company",
    "Source": "source_system",
    "Document Type": "document_type",
    "Purch. Doc. Category name": "document_category",
    "Item Type": "item_type",
    "Item Category": "item_category",
    "Spend area text": "spend_area",
    "Sub spend area text": "sub_spend_area",
    "Spend classification text": "spend_class",
    "GR-Based Inv. Verif.": "gr_based_invoicing",
    "Goods Receipt": "goods_receipt_required",
}
EVENT_FIELDS = {
    "concept:name": "activity",
    "time:timestamp": "event_ts",
    "User": "user_id",
    "org:resource": "resource",
    "Cumulative net worth (EUR)": "cumulative_value",
}
# Spend descriptions may legitimately be absent; everything else must be present.
OPTIONAL = {"Spend area text", "Sub spend area text", "Spend classification text"}

ITEM_COLUMNS = list(ITEM_FIELDS.values())
EVENT_COLUMNS = ["item_key", "event_seq", *EVENT_FIELDS.values()]


class SchemaError(ValueError):
    """The file does not have the attributes this loader was written for."""


def open_log(path: Path) -> BinaryIO:
    """Open a plain or gzip-compressed log for reading."""
    return gzip.open(path, "rb") if path.suffix == ".gz" else path.open("rb")


def _tag(element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _attributes(element, fields: dict[str, str], where: str) -> dict[str, str]:
    raw = {c.get("key"): c.get("value") for c in element if c.get("key") is not None}
    unknown = raw.keys() - fields.keys()
    missing = fields.keys() - raw.keys() - OPTIONAL
    if unknown or missing:
        raise SchemaError(f"{where}: unknown={sorted(unknown)} missing={sorted(missing)}")
    return {column: raw.get(name) or "" for name, column in fields.items()}


def read_cases(path: Path) -> Iterator[tuple[dict, list[dict]]]:
    """Yield (item, events) for each purchase order item, in file order."""
    root = None
    with open_log(path) as log:
        for action, element in iterparse(log, events=("start", "end")):
            if root is None:
                root = element
            if action != "end" or _tag(element) != "trace":
                continue
            events = [c for c in element if _tag(c) == "event"]
            for event in events:
                element.remove(event)
            item = _attributes(element, ITEM_FIELDS, "trace")
            key = item["item_key"]
            yield item, [
                {
                    "item_key": key,
                    "event_seq": seq,
                    **_attributes(e, EVENT_FIELDS, f"item {key} event {seq}"),
                }
                for seq, e in enumerate(events, start=1)
            ]
            root.clear()  # release processed cases


def to_csv(path: Path, items_csv: Path, events_csv: Path) -> tuple[int, int]:
    """Write items and events; return how many of each were read from the source."""
    items = events = 0
    with (
        items_csv.open("w", newline="", encoding="utf-8") as fi,
        events_csv.open("w", newline="", encoding="utf-8") as fe,
    ):
        wi = csv.DictWriter(fi, ITEM_COLUMNS)
        we = csv.DictWriter(fe, EVENT_COLUMNS)
        wi.writeheader()
        we.writeheader()
        for item, item_events in read_cases(path):
            wi.writerow(item)
            we.writerows(item_events)
            items += 1
            events += len(item_events)
    return items, events
