"""Load test: many reviewers with no pauses between clicks.

python tools/load_test.py --scale 10 --users 5,25,50
Client, web app and database share one computer, so these are lower bounds.
"""

import argparse
import multiprocessing as mp
import random
import threading
import time
from collections import defaultdict

import psycopg
from stack import Client, running

PROCESSES = 4


def worker(ports, cookies, days, cases, seconds, seed, results):
    timings, errors = [], defaultdict(int)

    def reviewer(cookie, n):
        rng = random.Random(seed * 1000 + n)
        client = Client(ports[n % len(ports)])
        client.headers["Cookie"] = cookie
        stop = time.perf_counter() + seconds
        while time.perf_counter() < stop:
            pick = rng.random()
            name, path = (
                ("list days", "/api/days") if pick < 0.05
                else ("open a day", f"/api/queue/{rng.choice(days)}") if pick < 0.30
                else ("open a case", f"/api/cases/{rng.choice(cases)}")
            )
            started = time.perf_counter()
            try:
                status, body = client.get(path)
                timings.append((name, time.perf_counter() - started))
                if status != 200:
                    errors[status] += 1
                elif pick > 0.85 and body["status"] == "open":
                    started = time.perf_counter()
                    status = client.post(f"{path}/decision",
                                         {"outcome": "problem", "note": "load test", "version": body["version"]})
                    timings.append(("decide", time.perf_counter() - started))
                    if status not in (200, 409):  # 409: another reviewer was quicker, as designed
                        errors[status] += 1
            except OSError:
                errors["connection"] += 1

    threads = [threading.Thread(target=reviewer, args=(c, n)) for n, c in enumerate(cookies)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    results.put((timings, dict(errors)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", type=int, default=1)
    parser.add_argument("--users", default="5,25,50")
    parser.add_argument("--seconds", type=float, default=8)
    parser.add_argument("--pool", type=int, default=10)
    parser.add_argument("--copies", type=int, default=1, help="web app copies sharing the load")
    args = parser.parse_args()
    with running(args.scale, args.pool, args.copies) as stack:
        with psycopg.connect(stack.owner) as con:
            days = [str(r[0]) for r in con.execute("SELECT day FROM queue_day")]
            cases = [r[0] for r in con.execute("SELECT case_id FROM review_case")]
        cookies = [Client(stack.web_port).log_in().headers["Cookie"] for _ in range(max(map(int, args.users.split(","))))]
        print(f"scale {args.scale}: {len(days)} days, {len(cases):,} cases, {args.copies} app copies x {args.pool} connections")
        print(f"{'users':>5} {'action':<12} {'requests':>8} {'per sec':>8} {'p50 ms':>7} {'p95 ms':>7} {'p99 ms':>7}")
        for users in map(int, args.users.split(",")):
            results = mp.Queue()
            workers = [
                mp.Process(target=worker, args=(stack.web_ports, cookies[:users][i::PROCESSES], days, cases, args.seconds, i, results))
                for i in range(PROCESSES)
            ]
            [w.start() for w in workers]
            parts = [results.get() for _ in workers]
            [w.join() for w in workers]
            grouped, errors = defaultdict(list), defaultdict(int)
            for timings, failed in parts:
                for name, seconds in timings:
                    grouped[name].append(seconds * 1000)
                    grouped["all"].append(seconds * 1000)
                for kind, count in failed.items():
                    errors[kind] += count
            for name in sorted(grouped):
                v = sorted(grouped[name])
                p50, p95, p99 = (v[int(len(v) * q)] for q in (0.5, 0.95, 0.99))
                print(f"{users:>5} {name:<12} {len(v):>8,} {len(v) / args.seconds:>8.0f} {p50:>7.1f} {p95:>7.1f} {p99:>7.1f}")
            print(f"{users:>5} errors: {dict(errors) or 'none'}")


if __name__ == "__main__":
    main()
