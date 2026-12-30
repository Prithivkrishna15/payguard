"""A disposable copy of the whole system for load tests and failure drills.

Uses its own PostgreSQL folder and ports, so it never touches the demo database.
"""

import contextlib
import http.client
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import duckdb
import psycopg

from p2p import accounts, db, priority
from p2p.backup import tool
from p2p.paths import WAREHOUSE
from p2p.publish import publish

PASSWORD = secrets.token_hex(12)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Stack:
    def __init__(self, folder: Path, pool: int = 10, copies: int = 1):
        self.data, self.folder, self.pool = folder / "pg", folder, pool
        self.db_port, self.web_ports = free_port(), [free_port() for _ in range(copies)]
        self.web_port = self.web_ports[0]
        self.owner = f"postgresql://postgres@127.0.0.1:{self.db_port}/postgres"
        self.web = {}

    def _pg(self, *args):
        subprocess.run([tool("pg_ctl", 16), "-D", str(self.data), "-w", *args], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def start_db(self):
        self._pg("-l", str(self.folder / "pg.log"), "-o", f"-p {self.db_port} -c listen_addresses=127.0.0.1", "start")

    def stop_db(self, mode="fast"):
        self._pg("-m", mode, "stop")

    def create(self, scale: int = 1):
        subprocess.run([tool("initdb", 16), "-D", str(self.data), "-U", "postgres", "-A", "trust", "-E", "UTF8", "--locale=C"],
                       check=True, stdout=subprocess.DEVNULL)
        self.start_db()
        db.migrate(self.owner)
        db.create_web_login(self.owner, PASSWORD)
        with duckdb.connect(str(WAREHOUSE), read_only=True) as warehouse:
            rows = priority.build(warehouse, "2018-09-01", "2018-11-18")
        with psycopg.connect(self.owner) as con:
            publish(con, rows)
            for role in accounts.ROLES:
                accounts.save(con, role, role, PASSWORD)
            for n in range(1, scale):  # copies of the real queue, shifted in time
                con.execute(
                    "INSERT INTO queue_day SELECT day + %(d)s, policy_version, candidates, expected_share, published_at "
                    "FROM queue_day WHERE day < '2018-11-19'", {"d": n * 100})
                con.execute(
                    "INSERT INTO review_case (day, lane, rank, item_key, as_of, priority, order_value, item, reason, actual) "
                    "SELECT day + %(d)s, lane, rank, item_key || %(s)s, as_of, priority, order_value, item, reason, actual "
                    "FROM review_case WHERE day < '2018-11-19'", {"d": n * 100, "s": f"~{n}"})
                con.execute(
                    "INSERT INTO item_event SELECT event_id || %(s)s, item_key || %(s)s, event_seq, activity, event_ts, "
                    "known_at, user_id FROM item_event WHERE item_key NOT LIKE '%%~%%'", {"s": f"~{n}"})
        with psycopg.connect(self.owner, autocommit=True) as con:
            con.execute("ANALYZE")

    def start_web(self):
        for port in self.web_ports:
            self._start_copy(port)
        self.wait_ready()

    def _start_copy(self, port: int):
        env = {k: v for k, v in os.environ.items() if not k.startswith("PAYGUARD")} | {
            "PAYGUARD_DB": f"postgresql://payguard_web:{PASSWORD}@127.0.0.1:{self.db_port}/postgres",
            "PAYGUARD_POOL": str(self.pool), "PORT": str(port), "PAYGUARD_PROXIES": "1",
        }
        with (self.folder / "web.log").open("ab") as out:
            self.web[port] = subprocess.Popen([sys.executable, "-m", "p2p.web.app"], env=env, stdout=out, stderr=out)

    def wait_ready(self, seconds=30) -> float:
        started = time.perf_counter()
        while time.perf_counter() - started < seconds:
            with contextlib.suppress(OSError, http.client.HTTPException):
                if all(Client(port).get("/readyz")[0] == 200 for port in self.web_ports):
                    return time.perf_counter() - started
            time.sleep(0.05)
        raise TimeoutError((self.folder / "web.log").read_text(errors="replace")[-2000:])

    def close(self):
        for process in self.web.values():
            process.kill()
            process.wait()
        with contextlib.suppress(subprocess.CalledProcessError):
            self.stop_db("immediate")


@contextlib.contextmanager
def running(scale: int = 1, pool: int = 10, copies: int = 1):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        stack = Stack(Path(folder), pool, copies)
        try:
            stack.create(scale)
            stack.start_web()
            yield stack
        finally:
            stack.close()


class Client:
    """A small keep-alive HTTP client, light enough not to be the bottleneck."""

    def __init__(self, port: int):
        self.con = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        # Every simulated person has their own address, as real visitors would, so they do not share one sign-in limit.
        self.headers = {"Content-Type": "application/json", "X-Forwarded-For": f"simulated-{secrets.token_hex(4)}"}

    def request(self, method, path, body=None):
        try:
            self.con.request(method, path, json.dumps(body) if body is not None else None, self.headers)
            response = self.con.getresponse()
            data = response.read()
        except (OSError, http.client.HTTPException):
            self.con.close()
            raise
        return response.status, response.headers, data

    def get(self, path):
        status, _, data = self.request("GET", path)
        return status, json.loads(data) if status == 200 else None

    def post(self, path, body):
        return self.request("POST", path, body)[0]

    def log_in(self, role="reviewer"):
        status, headers, _ = self.request("POST", "/api/login", {"username": role, "password": PASSWORD})
        assert status == 200
        self.headers["Cookie"] = headers["set-cookie"].split(";")[0]
        return self
