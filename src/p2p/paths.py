"""Where things live. No other imports, so the web app stays small."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WAREHOUSE = ROOT / "data/warehouse/p2p.duckdb"
LOCAL_DATA = Path.home() / ".payguard"  # outside synced folders, which can corrupt a live database
