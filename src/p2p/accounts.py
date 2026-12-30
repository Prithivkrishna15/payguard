"""Accounts, passwords and sessions."""

import argparse
import getpass
import hashlib
import hmac
import os
import secrets

import psycopg
from psycopg.rows import tuple_row

from p2p import db

ROLES = ("auditor", "reviewer", "lead")
MAX_FAILURES, LOCK_MINUTES, SESSION_HOURS = 5, 15, 8
_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT).hex()}"


def password_matches(password: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    found = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **_SCRYPT)
    return hmac.compare_digest(found, bytes.fromhex(digest))


# Checked when the username does not exist, so both failures take the same time.
_NOBODY = hash_password(secrets.token_hex(16))


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(con: psycopg.Connection, username: str) -> str:
    con.execute("DELETE FROM session WHERE expires_at < now()")
    token = secrets.token_urlsafe(32)
    con.execute(
        "INSERT INTO session VALUES (%s, %s, now() + make_interval(hours => %s))",
        [token_hash(token), username, SESSION_HOURS],
    )
    return token


def start_demo(con: psycopg.Connection, username: str) -> str | None:
    """A session for the public demo account, without a password. Only ever for a read-only account."""
    if not con.execute("SELECT 1 FROM account WHERE username = %s AND role = 'auditor'", [username]).fetchone():
        return None
    return start_session(con, username)


def log_in(con: psycopg.Connection, username: str, password: str) -> tuple[tuple[str, str] | None, bool]:
    """Return ((session token, role) or None, whether to record it). Does not say which part was wrong.

    Unknown names and attempts on a locked account are not recorded. Otherwise a stranger could fill
    the audit log, which nobody can empty. At most five failures per account are recorded per lock.
    """
    row = con.cursor(row_factory=tuple_row).execute(
        "SELECT password_hash, role, coalesce(locked_until > now(), false) FROM account WHERE username = %s FOR UPDATE",
        [username],
    ).fetchone()
    matches = password_matches(password, row[0] if row else _NOBODY)
    if row is None or row[2]:
        return None, False
    if not matches:
        con.execute(
            "UPDATE account SET failed_logins = CASE WHEN failed_logins + 1 >= %(max)s THEN 0 ELSE failed_logins + 1 END, "
            "locked_until = CASE WHEN failed_logins + 1 >= %(max)s THEN now() + make_interval(mins => %(mins)s) END "
            "WHERE username = %(user)s",
            {"max": MAX_FAILURES, "mins": LOCK_MINUTES, "user": username},
        )
        return None, True
    con.execute("UPDATE account SET failed_logins = 0, locked_until = NULL WHERE username = %s", [username])
    return (start_session(con, username), row[1]), True


def save(con: psycopg.Connection, username: str, role: str, password: str) -> None:
    con.execute(
        "INSERT INTO account (username, role, password_hash) VALUES (%s, %s, %s) ON CONFLICT (username) DO UPDATE "
        "SET role = excluded.role, password_hash = excluded.password_hash, failed_logins = 0, locked_until = NULL",
        [username, role, hash_password(password)],
    )
    con.execute("DELETE FROM session WHERE username = %s", [username])


def main() -> None:
    parser = argparse.ArgumentParser(description="Create or reset an account")
    parser.add_argument("username", nargs="?")
    parser.add_argument("role", nargs="?", choices=ROLES)
    parser.add_argument("--visitor", action="store_true",
                        help="create the read-only account for the public demo; nobody can sign in to it with a password")
    parser.add_argument("--demo", action="store_true", help="create one local account per role with random passwords")
    args = parser.parse_args()
    if args.demo and not db.is_local():
        parser.error("--demo is for the local database only")
    if not (args.demo or args.visitor) and not (args.username and args.role):
        parser.error("give a username and a role, or --visitor, or --demo")
    url = db.owner_dsn()
    db.migrate(url)
    with psycopg.connect(url) as con:
        if args.demo:
            logins = {role: secrets.token_urlsafe(9) for role in ROLES}
            for role, password in logins.items():
                save(con, role, role, password)
            path = db.LOCAL_DATA / "demo-logins.txt"
            path.write_text("".join(f"{r}  {p}\n" for r, p in logins.items()), encoding="utf-8")
            print(f"Local demo logins written to {path}")
        elif args.visitor:
            save(con, "visitor", "auditor", secrets.token_urlsafe(32))
            print("Saved. Set PAYGUARD_DEMO_ACCOUNT=visitor on the web app to switch the demo on.")
        else:
            # PAYGUARD_NEW_PASSWORD lets a deployment script create accounts without a prompt.
            password = os.environ.get("PAYGUARD_NEW_PASSWORD") or getpass.getpass("New password (12 or more characters): ")
            if len(password) < 12:
                parser.error("password is too short")
            save(con, args.username, args.role, password)
            print("Saved")


if __name__ == "__main__":
    main()
