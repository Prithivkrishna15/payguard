"""Back up the review database and prove that the copy restores.

A backup that has never been restored is only a hope, so every run restores the
new file into a temporary database and compares it with the original.
"""

import argparse
import contextlib
import re
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from psycopg import sql

from p2p import db
from p2p.paths import LOCAL_DATA

TABLES = ("ranking_policy", "queue_day", "review_case", "item_event", "item_alert", "account", "audit_log")
KEEP = 14


def tool(name: str, major: int) -> str:
    """Find a PostgreSQL command of the server's own version, on the PATH or in the bundled server.

    Mixing versions can produce a backup that the server cannot restore.
    """
    options = [shutil.which(name)]
    with contextlib.suppress(ImportError):
        import pixeltable_pgserver

        options += [str(p) for p in Path(pixeltable_pgserver.__file__).parent.rglob(f"bin/{name}*") if p.stem == name]
    for path in filter(None, options):
        version = subprocess.run([path, "--version"], capture_output=True, text=True, check=True).stdout
        if re.search(rf"\b{major}\.\d", version):
            return path
    raise SystemExit(f"Install the PostgreSQL {major} client tools: no matching {name} was found")


def server_major(url: str) -> int:
    with psycopg.connect(url) as con:
        return con.info.server_version // 10_000


def fingerprint(url: str) -> dict[str, tuple]:
    """Row count and content checksum of every table, from one consistent snapshot."""
    with psycopg.connect(url) as con:
        con.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        con.execute("SET LOCAL TIME ZONE 'UTC'")
        return {
            t: con.execute(
                sql.SQL("SELECT count(*), sum(hashtextextended(t::text, 0)) FROM {} t").format(sql.Identifier(t))
            ).fetchone()
            for t in TABLES
        }


def back_up(url: str, folder: Path) -> tuple[Path, float]:
    """Return the verified file and how many seconds the restore took."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"payguard-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.dump"
    partial = path.with_suffix(".partial")
    major = server_major(url)
    before = fingerprint(url)
    # Sessions are left out: a restored copy must not keep old sign-ins alive.
    subprocess.run(
        [tool("pg_dump", major), "--format=custom", "--no-owner", "--exclude-table-data=session", f"--file={partial}", url],
        check=True,
    )
    trial = f"payguard_restore_{int(time.time())}"
    with psycopg.connect(url, autocommit=True) as con:
        con.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(trial)))
        try:
            target = psycopg.conninfo.make_conninfo(url, dbname=trial)
            started = time.perf_counter()
            subprocess.run([tool("pg_restore", major), "--no-owner", "--exit-on-error", f"--dbname={target}", str(partial)], check=True)
            seconds = time.perf_counter() - started
            restored = fingerprint(target)
        finally:
            con.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(trial)))
    # Rows may have been added while we worked; the copy must match the state before or after.
    if restored != before and restored != fingerprint(url):
        partial.unlink()
        raise SystemExit("Backup failed: the restored copy differs from the original")
    partial.rename(path)
    for old in sorted(folder.glob("payguard-*.dump"))[:-KEEP]:
        old.unlink()
    return path, seconds


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=LOCAL_DATA / "backups")
    path, seconds = back_up(db.owner_dsn(), parser.parse_args().folder)
    print(f"Saved and test-restored in {seconds:.1f}s: {path} ({path.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
