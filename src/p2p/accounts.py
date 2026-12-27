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


def log_in(con: psycopg.Connection, username: str, password: str) -> tuple[str, str] | None:
    """Return (session token, role), or None. Does not say which part was wrong."""
    row = con.cursor(row_factory=tuple_row).execute(
        "SELECT password_hash, role, coalesce(locked_until > now(), false) FROM account WHERE username = %s FOR UPDATE",
        [username],
    ).fetchone()
    matches = password_matches(password, row[0] if row else _NOBODY)
    if row is None or row[2]:
        return None
    if not matches:
        con.execute(
            "UPDATE account SET failed_logins = CASE WHEN failed_logins + 1 >= %(max)s THEN 0 ELSE failed_logins + 1 END, "
            "locked_until = CASE WHEN failed_logins + 1 >= %(max)s THEN now() + make_interval(mins => %(mins)s) END "
            "WHERE username = %(user)s",
            {"max": MAX_FAILURES, "mins": LOCK_MINUTES, "user": username},
        )
        return None
    con.execute("UPDATE account SET failed_logins = 0, locked_until = NULL WHERE username = %s", [username])
    con.execute("DELETE FROM session WHERE expires_at < now()")
    token = secrets.token_urlsafe(32)
    con.execute(
        "INSERT INTO session VALUES (%s, %s, now() + make_interval(hours => %s))",
        [token_hash(token), username, SESSION_HOURS],
    )
    return token, row[1]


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
    parser.add_argument("--demo", action="store_true", help="create one local account per role with random passwords")
    args = parser.parse_args()
    if args.demo and not db.is_local():
        parser.error("--demo is for the local database only")
    if not args.demo and not (args.username and args.role):
        parser.error("give a username and a role, or --demo")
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
        else:
            # PAYGUARD_NEW_PASSWORD lets a deployment script create accounts without a prompt.
            password = os.environ.get("PAYGUARD_NEW_PASSWORD") or getpass.getpass("New password (12 or more characters): ")
            if len(password) < 12:
                parser.error("password is too short")
            save(con, args.username, args.role, password)
            print("Saved")


if __name__ == "__main__":
    main()
