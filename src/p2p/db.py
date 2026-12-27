"""PostgreSQL connections and schema.

On a server, set two addresses so the public web app never holds owner rights:
  PAYGUARD_DB        the web app's limited login (payguard_web)
  PAYGUARD_OWNER_DB  the owner: used by setup, publish, accounts and backup only
With neither set, a private PostgreSQL starts in ~/.payguard for local use.
"""

import argparse
import os

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from p2p.paths import LOCAL_DATA, ROOT

_local_server = None  # keeps the bundled server alive for the life of this process


def is_local() -> bool:
    return not (os.environ.get("PAYGUARD_DB") or os.environ.get("PAYGUARD_OWNER_DB"))


def _address(variable: str) -> str:
    if not is_local():
        if not os.environ.get(variable):
            raise SystemExit(f"Set {variable} for this command")
        return os.environ[variable]
    global _local_server
    if _local_server is None:
        import pixeltable_pgserver

        data = LOCAL_DATA / "postgres"
        data.mkdir(parents=True, exist_ok=True)
        _local_server = pixeltable_pgserver.get_server(data)
    return _local_server.get_uri()


def web_dsn() -> str:
    return _address("PAYGUARD_DB")


def owner_dsn() -> str:
    return _address("PAYGUARD_OWNER_DB")


def migrate(url: str) -> list[int]:
    """Apply the numbered files in sql/app that this database has not had yet, all or nothing."""
    applied = []
    with psycopg.connect(url) as con:
        con.execute("SELECT pg_advisory_xact_lock(727401)")
        con.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TIMESTAMPTZ DEFAULT now())")
        current = con.execute("SELECT max(version) FROM schema_version").fetchone()[0]
        if current is None and con.execute("SELECT to_regclass('public.review_case')").fetchone()[0]:
            con.execute("INSERT INTO schema_version (version) VALUES (1)")  # made before versions were recorded
            current = 1
        for path in sorted((ROOT / "sql/app").glob("[0-9]*.sql")):
            version = int(path.name.split("_")[0])
            if version > (current or 0):
                con.execute(path.read_text(encoding="utf-8"))
                con.execute("INSERT INTO schema_version (version) VALUES (%s)", [version])
                applied.append(version)
    return applied


def create_web_login(url: str, password: str) -> None:
    """Create or update the login the web app uses. Its only rights are those of payguard_app."""
    if len(password) < 16:
        raise SystemExit("PAYGUARD_WEB_PASSWORD must have at least 16 characters")
    with psycopg.connect(url) as con:
        exists = con.execute("SELECT 1 FROM pg_roles WHERE rolname = 'payguard_web'").fetchone()
        con.execute(
            sql.SQL("{} ROLE payguard_web LOGIN PASSWORD {}").format(
                sql.SQL("ALTER" if exists else "CREATE"), sql.Literal(password)
            )
        )
        con.execute("GRANT payguard_app TO payguard_web")


def app_pool(url: str) -> ConnectionPool:
    """Connections that have only the application's limited rights. Rows come back as dicts."""

    def limit(con: psycopg.Connection) -> None:
        con.execute("SET ROLE payguard_app")
        con.execute("SET statement_timeout = '5s'")
        con.execute("SET TIME ZONE 'UTC'")
        con.commit()

    size = int(os.environ.get("PAYGUARD_POOL", "10"))
    return ConnectionPool(url, min_size=1, max_size=size, timeout=5, configure=limit, open=False,
                          kwargs={"row_factory": dict_row}, check=ConnectionPool.check_connection)


def main() -> None:
    argparse.ArgumentParser(description="Create the schema and the web app's login").parse_args()
    url = owner_dsn()
    migrate(url)
    if not is_local():
        create_web_login(url, os.environ.get("PAYGUARD_WEB_PASSWORD", ""))
    print("Database is ready")


if __name__ == "__main__":
    main()
