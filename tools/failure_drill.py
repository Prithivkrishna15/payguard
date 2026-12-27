"""Break the system on purpose while people are using it, then check that nothing was lost.

  1. Kill the web app without warning, and start it again.
  2. Crash the database, and start it again. The web app is not restarted.
  3. Back up, restore, compare.

Rule: every decision a user was told is saved must exist, with exactly one audit entry.
"""

import http.client
import queue
import threading
import time
from pathlib import Path

import psycopg
from stack import Client, running

from p2p.backup import back_up


def main() -> None:
    with running() as stack, psycopg.connect(stack.owner) as con:
        todo = queue.Queue()
        for (case,) in con.execute("SELECT case_id FROM review_case ORDER BY case_id").fetchall():
            todo.put(case)
        con.close()
        cookie = Client(stack.web_port).log_in().headers["Cookie"]
        told_saved, refused, lost_contact, stop = [], [], [], threading.Event()

        def reviewer():
            client = Client(stack.web_port)
            client.headers["Cookie"] = cookie
            while not stop.is_set():
                try:
                    case = todo.get_nowait()
                except queue.Empty:
                    return
                try:
                    status = client.post(f"/api/cases/{case}/decision", {"outcome": "problem", "note": "drill", "version": 1})
                    (told_saved if status == 200 else refused).append((case, status))
                except (OSError, http.client.HTTPException):
                    lost_contact.append(case)  # the user saw an error; it may or may not have been saved
                time.sleep(0.02)

        threads = [threading.Thread(target=reviewer) for _ in range(8)]
        [t.start() for t in threads]

        time.sleep(1.5)
        port, before = stack.web_port, len(told_saved)
        stack.web[port].kill()
        stack.web[port].wait()
        started = time.perf_counter()
        stack._start_copy(port)
        stack.wait_ready()
        print(f"1. Web app killed after {before} saved decisions; answering again {time.perf_counter() - started:.1f}s after restart")

        time.sleep(1.5)
        before = len(told_saved)
        stack.stop_db("immediate")  # no clean shutdown: the same as a crash
        time.sleep(0.5)
        during = Client(port).get("/readyz")[0]
        started = time.perf_counter()
        stack.start_db()
        stack.wait_ready()
        print(f"2. Database crashed after {before} saved decisions; readiness said {during}; "
              f"working again {time.perf_counter() - started:.1f}s after the database was started")
        time.sleep(1.5)
        stop.set()
        [t.join() for t in threads]

        with psycopg.connect(stack.owner) as con:
            decided = {r[0] for r in con.execute("SELECT case_id FROM review_case WHERE status = 'problem'")}
            entries = dict(con.execute("SELECT case_id, count(*) FROM audit_log WHERE action = 'decision' GROUP BY 1").fetchall())
        saved = {c for c, _ in told_saved}
        print(f"   {len(saved)} decisions confirmed to users, {len(refused)} refused with {sorted({s for _, s in refused})}, "
              f"{len(lost_contact)} cut off ({len(decided - saved)} of those had been saved)")
        assert saved <= decided, "a confirmed decision was lost"
        assert decided == set(entries) and set(entries.values()) == {1}, "decisions and audit entries do not match"
        assert decided - saved <= set(lost_contact) | {c for c, _ in refused}
        print("   Confirmed decisions lost: 0. Decisions without exactly one audit entry: 0")

        started = time.perf_counter()
        path, restore = back_up(stack.owner, Path(stack.folder) / "backups")
        print(f"3. Backup and verified restore in {time.perf_counter() - started:.1f}s "
              f"(restore alone {restore:.1f}s, {path.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
