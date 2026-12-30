"""The review application against a real, temporary PostgreSQL. All data is made up."""

import contextlib
import json
import threading
import uuid
from datetime import UTC, date, datetime

import psycopg
import pytest
from fastapi.testclient import TestClient

from p2p import accounts, backup, db
from p2p.publish import publish
from p2p.web.app import create_app
from p2p.web.limits import RateLimit

DAY, AS_OF = date(2018, 9, 3), datetime(2018, 9, 4, tzinfo=UTC)
PASSWORDS = {role: f"test-only-{role}" for role in accounts.ROLES}


def t(day, hour=9):
    return datetime(2018, 9, day, hour, tzinfo=UTC)


ROWS = {
    "days": [(DAY, 700, 0.7)],
    "cases": [
        (DAY, "risk", 1, "A", AS_OF, 50.0, 100.0, '{"vendor": "v1"}', '{"vendor_rate": 0.5}', True),
        (DAY, "control", 1, "B", AS_OF, 80.0, 80.0, '{"vendor": "v2"}', "{}", None),
    ],
    "events": [
        ("A#1", "A", 1, "Create Purchase Order Item", t(1), t(1), "user_1"),
        ("A#2", "A", 2, "Vendor creates invoice", t(2), t(10), "NONE"),
        ("A#3", "A", 3, "Record Goods Receipt", t(3), t(3), "user_2"),
        ("A#4", "A", 4, "Remove Payment Block", t(20), t(20), "user_3"),
        ("B#1", "B", 1, "Clear Invoice", t(3), t(3), "user_4"),
    ],
    "alerts": [
        ("PAID_BEFORE_RECEIPT", "B", "high", "Paid early", "Late receipt", t(3), ["B#1"]),
        ("ORDER_AFTER_INVOICE", "A", "low", "Late order", "Urgent", t(10), ["A#1"]),
    ],
}


@pytest.fixture(scope="session")
def server(tmp_path_factory):
    import pixeltable_pgserver

    instance = pixeltable_pgserver.get_server(tmp_path_factory.mktemp("postgres"))
    url = instance.get_uri()
    with psycopg.connect(url, autocommit=True) as con:
        for setting in ("fsync", "synchronous_commit", "full_page_writes"):  # throwaway data: speed over safety
            con.execute(f"ALTER SYSTEM SET {setting} = off")
        con.execute("SELECT pg_reload_conf()")
        con.execute("CREATE DATABASE template_review")
    template = psycopg.conninfo.make_conninfo(url, dbname="template_review")
    db.migrate(template)
    with psycopg.connect(template) as con:
        publish(con, ROWS)
        for role, password in PASSWORDS.items():
            accounts.save(con, role, role, password)
    yield url
    instance.cleanup()


@pytest.fixture
def url(server):
    name = f"t_{uuid.uuid4().hex}"
    with psycopg.connect(server, autocommit=True) as con:
        con.execute(f"CREATE DATABASE {name} TEMPLATE template_review")
    return psycopg.conninfo.make_conninfo(server, dbname=name)


@pytest.fixture
def client_for(url):
    with contextlib.ExitStack() as stack:
        shared = stack.enter_context(TestClient(create_app(db.app_pool(url), secure_cookies=False, allowed_hosts=["testserver"])))

        def make(role=None):
            client = TestClient(shared.app)
            if role:
                assert client.post("/api/login", json={"username": role, "password": PASSWORDS[role]}).status_code == 200
            return client

        yield make


def case_id(client, item="A"):
    return next(c["case_id"] for c in client.get(f"/api/queue/{DAY}").json()["cases"] if c["item_key"] == item)


def decide(client, case, outcome="no_problem", version=1, note="looked at it", **kwargs):
    return client.post(f"/api/cases/{case}/decision", json={"outcome": outcome, "note": note, "version": version}, **kwargs)


# --- what a reviewer sees -------------------------------------------------------

def test_the_screen_says_the_orders_are_from_2018(client_for):
    page = client_for().get("/")
    assert page.status_code == 200
    assert "purchase orders from 2018" in page.text


def test_queue_lists_control_alerts_first_and_never_the_answer(client_for):
    queue = client_for("reviewer").get(f"/api/queue/{DAY}")
    assert [c["item_key"] for c in queue.json()["cases"]] == ["B", "A"]
    assert "actual" not in queue.text and "needed_manual" not in queue.text


def test_the_future_is_hidden_until_the_case_is_decided(client_for):
    client = client_for("reviewer")
    case = case_id(client)
    before = client.get(f"/api/cases/{case}")
    assert [e["event_id"] for e in before.json()["events"]] == ["A#1", "A#3"]
    assert before.json()["alerts"] == []  # its alert was not knowable yet
    assert "needed_manual_unblock" not in before.json() and "actual" not in before.text
    decide(client, case, "waiting")
    assert "needed_manual_unblock" not in client.get(f"/api/cases/{case}").json()
    decide(client, case, version=2)
    after = client.get(f"/api/cases/{case}").json()
    assert after["needed_manual_unblock"] is True
    assert [e["event_id"] for e in after["events"] if e["later"]] == ["A#2", "A#4"]


def test_alert_names_the_events_that_broke_the_control(client_for):
    client = client_for("auditor")
    case = client.get(f"/api/cases/{case_id(client, 'B')}").json()
    assert case["alerts"][0]["trigger_ids"] == ["B#1"]
    assert "B#1" in [e["event_id"] for e in case["events"]]


# --- who may do what ------------------------------------------------------------

@pytest.mark.parametrize("path", ["/api/me", "/api/days", f"/api/queue/{DAY}", "/api/cases/1", "/api/audit"])
def test_reading_requires_sign_in(client_for, path):
    assert client_for().get(path).status_code == 401


@pytest.mark.parametrize("role, can_decide, can_reopen, can_audit",
                         [("auditor", 403, 403, 200), ("reviewer", 200, 403, 403), ("lead", 200, 200, 200)])
def test_roles(client_for, role, can_decide, can_reopen, can_audit):
    client = client_for(role)
    case = case_id(client)
    assert decide(client, case).status_code == can_decide
    if can_decide != 200:
        assert decide(client_for("reviewer"), case).status_code == 200
    assert client.post(f"/api/cases/{case}/reopen", json={"note": "second look", "version": 2}).status_code == can_reopen
    assert client.get("/api/audit").status_code == can_audit


def test_account_locks_after_repeated_failures_and_records_them(client_for, url):
    client = client_for()
    for _ in range(accounts.MAX_FAILURES):
        assert client.post("/api/login", json={"username": "reviewer", "password": "wrong"}).status_code == 401
    right = {"username": "reviewer", "password": PASSWORDS["reviewer"]}
    assert client.post("/api/login", json=right).status_code == 401
    with psycopg.connect(url) as con:
        # The sixth attempt met a locked account, so it is refused but not recorded.
        assert con.execute("SELECT count(*) FROM audit_log WHERE action = 'sign-in failed'").fetchone() == (5,)
        con.execute("UPDATE account SET locked_until = now() - interval '1 second'")
    assert client.post("/api/login", json=right).status_code == 200


def test_unknown_user_gets_the_same_answer_as_a_wrong_password(client_for):
    client = client_for()
    a = client.post("/api/login", json={"username": "nobody", "password": "wrong"})
    b = client.post("/api/login", json={"username": "lead", "password": "wrong"})
    assert (a.status_code, a.json()) == (b.status_code, b.json())


def test_signed_out_and_expired_sessions_stop_working(client_for, url):
    client = client_for("reviewer")
    token = client.cookies["payguard_session"]
    assert client.post("/api/logout").status_code == 204
    client.cookies.set("payguard_session", token)
    assert client.get("/api/me").status_code == 401
    other = client_for("lead")
    with psycopg.connect(url) as con:
        assert con.execute("SELECT count(*) FROM session WHERE token_hash = %s", [other.cookies["payguard_session"]]).fetchone() == (0,)
        con.execute("UPDATE session SET expires_at = now()")
    assert other.get("/api/me").status_code == 401


def test_cookie_is_protected(url):
    app = create_app(db.app_pool(url), allowed_hosts=["testserver"])
    with TestClient(app) as client:
        cookie = client.post("/api/login", json={"username": "lead", "password": PASSWORDS["lead"]}).headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie


def test_other_websites_cannot_submit_decisions(client_for):
    client = client_for("reviewer")
    case = case_id(client)
    assert decide(client, case, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/healthz", headers={"Host": "evil.example"}).status_code == 400
    assert decide(client, case, headers={"Origin": "http://testserver"}).status_code == 200


# --- a public demo cannot be spoiled by strangers -------------------------------

@pytest.fixture
def demo(url):
    """demo(**settings) -> a client of an app with the public demo switched on."""
    with psycopg.connect(url) as con:
        accounts.save(con, "visitor", "auditor", "nobody-knows-this")
    with contextlib.ExitStack() as stack:
        yield lambda **settings: stack.enter_context(TestClient(create_app(
            db.app_pool(url), secure_cookies=False, allowed_hosts=["testserver"], **{"demo_account": "visitor"} | settings)))


def audit_count(url):
    with psycopg.connect(url) as con:
        return con.execute("SELECT count(*) FROM audit_log").fetchone()[0]


def test_a_visitor_can_look_but_not_change_anything(demo, url):
    client, before = demo(), audit_count(url)
    assert client.get("/api/demo").json() == {"available": True}
    assert client.post("/api/demo").json() == {"username": "visitor", "role": "auditor"}
    case = case_id(client)
    assert client.get(f"/api/cases/{case}").status_code == 200
    assert decide(client, case).status_code == 403
    assert client.post(f"/api/cases/{case}/reopen", json={"note": "let me in", "version": 1}).status_code == 403
    assert client.post("/api/logout").status_code == 204
    assert client.get("/api/me").status_code == 401
    assert audit_count(url) == before


def test_wrong_passwords_cannot_lock_visitors_out(demo):
    client = demo()
    for _ in range(accounts.MAX_FAILURES):
        client.post("/api/login", json={"username": "visitor", "password": "wrong"})
    assert client.post("/api/demo").status_code == 200


@pytest.mark.parametrize("account", [None, "reviewer", "lead", "missing"])
def test_the_demo_is_off_by_default_and_only_for_a_read_only_account(demo, account):
    client = demo(demo_account=account)
    assert client.post("/api/demo").status_code == 404
    assert client.get("/api/me").status_code == 401


def test_failed_sign_ins_cannot_fill_the_audit_log(demo, url):
    client, before = demo(sign_ins_per_minute=1e9), audit_count(url)
    for n in range(12):
        client.post("/api/login", json={"username": f"stranger{n}", "password": "wrong"})
        client.post("/api/login", json={"username": "lead", "password": "wrong"})
    assert audit_count(url) - before == accounts.MAX_FAILURES


def test_sign_ins_are_limited_per_visitor(demo):
    client = demo(proxies=1)

    def attempt(address):
        return client.post("/api/login", json={"username": "x", "password": "y"}, headers={"X-Forwarded-For": address})

    # The first address is made up by the visitor, so changing it must not help.
    answers = [attempt(f"10.0.0.{n}, 203.0.113.7") for n in range(12)]
    assert [a.status_code for a in answers] == [401] * 10 + [429] * 2
    assert answers[-1].headers["retry-after"] == "60"
    assert attempt("203.0.113.8").status_code == 401  # somebody else is not affected
    assert client.post("/api/demo", headers={"X-Forwarded-For": "203.0.113.7"}).status_code == 429


def test_the_limit_refills_and_forgets_quiet_visitors():
    now = [0.0]
    limit = RateLimit(per_minute=60, burst=2, clock=lambda: now[0])
    assert [limit.allow("a") for _ in range(3)] == [True, True, False]
    now[0] = 1.0
    assert [limit.allow("a") for _ in range(2)] == [True, False]
    for n in range(10_001):
        limit.allow(str(n))
    assert len(limit._visitors) == 10_000


@pytest.mark.parametrize("path, body", [
    ("/api/login", {"username": "a\0b", "password": "x"}),
    ("/api/cases/1/decision", {"outcome": "problem", "note": "a zero \0 here", "version": 1}),
    ("/api/cases/1/reopen", {"note": "a zero \0 here", "version": 1}),
])
def test_text_the_database_cannot_store_is_refused(client_for, path, body):
    assert client_for("lead").post(path, json=body).status_code == 422


# --- decisions are safe ---------------------------------------------------------

def test_two_reviewers_at_once_produce_one_decision(client_for, url):
    clients = [client_for("reviewer"), client_for("lead")]
    case = case_id(clients[0])
    gate, results = threading.Barrier(2), []

    def go(client):
        gate.wait()
        results.append(decide(client, case).status_code)

    threads = [threading.Thread(target=go, args=[c]) for c in clients]
    [x.start() for x in threads]
    [x.join() for x in threads]
    assert sorted(results) == [200, 409]
    with psycopg.connect(url) as con:
        assert con.execute("SELECT count(*) FROM audit_log WHERE action = 'decision'").fetchone() == (1,)


def test_no_decision_is_saved_if_its_audit_entry_fails(client_for, url):
    client = client_for("reviewer")
    case = case_id(client)
    with psycopg.connect(url) as con:
        con.execute("ALTER TABLE audit_log ADD CONSTRAINT broken CHECK (action <> 'decision')")
    response = decide(client, case)
    assert response.status_code == 500 and "audit" not in response.text
    with psycopg.connect(url) as con:
        assert con.execute("SELECT status, version FROM review_case WHERE case_id = %s", [case]).fetchone() == ("open", 1)


@pytest.mark.parametrize("body", [
    {"outcome": "problem", "note": "", "version": 1},
    {"outcome": "problem", "note": "         ", "version": 1},
    {"outcome": "approved", "note": "long enough", "version": 1},
    {"outcome": "no_problem", "note": "x" * 1001, "version": 1},
    {"outcome": "no_problem"},
])
def test_invalid_decisions_are_refused(client_for, body):
    client = client_for("reviewer")
    assert client.post(f"/api/cases/{case_id(client)}/decision", json=body).status_code == 422


def test_unknown_case_and_day(client_for):
    client = client_for("reviewer")
    assert decide(client, 999_999).status_code == 404
    assert client.get("/api/queue/1999-01-01").status_code == 404


def test_reopening_keeps_the_original_decision_on_record(client_for):
    client = client_for("lead")
    case = case_id(client)
    decide(client, case, "problem", note="paid twice")
    client.post(f"/api/cases/{case}/reopen", json={"note": "wrong vendor", "version": 2})
    history = client.get(f"/api/cases/{case}").json()["history"]
    assert [(h["action"], h["detail"]["note"]) for h in history] == [("decision", "paid twice"), ("reopened", "wrong vendor")]


# --- the database protects itself -----------------------------------------------

@pytest.mark.parametrize("sql", ["UPDATE audit_log SET actor = 'x'", "DELETE FROM audit_log", "TRUNCATE audit_log"])
def test_even_the_owner_cannot_rewrite_the_audit_log(url, sql):
    with psycopg.connect(url) as con, pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        con.execute(sql)


@pytest.mark.parametrize("sql", [
    "UPDATE review_case SET order_value = 0", "DELETE FROM review_case", "UPDATE account SET role = 'lead'",
    "INSERT INTO audit_log (actor, action, request_id, at) VALUES ('x', 'x', 'x', '2000-01-01')", "DROP TABLE audit_log",
])
def test_the_application_has_limited_rights(url, sql):
    with psycopg.connect(url) as con:
        con.execute("SET ROLE payguard_app")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            con.execute(sql)


def test_publishing_again_keeps_decisions(client_for, url):
    client = client_for("reviewer")
    case = case_id(client)
    decide(client, case, "problem")
    with psycopg.connect(url) as con:
        assert publish(con, ROWS) == 0
    assert client.get(f"/api/cases/{case}").json()["status"] == "problem"


def test_a_failed_publish_leaves_nothing_behind(url):
    later = date(2018, 9, 4)
    broken = ROWS | {"days": [(later, 1, 1.0)], "cases": [(later, "risk", 1, "C", AS_OF, 1.0, 1.0, "not json", "{}", None)]}
    with psycopg.connect(url) as con:
        with pytest.raises(psycopg.DataError):
            publish(con, broken)
        assert con.execute("SELECT count(*) FROM queue_day").fetchone() == (1,)


# --- operations -----------------------------------------------------------------

def test_every_request_is_logged_with_its_id_but_not_its_contents(client_for, caplog):
    caplog.set_level("INFO", "payguard")
    client = client_for("reviewer")
    response = decide(client, case_id(client), headers={"X-Request-ID": "trace-12345"}, note="confidential words")
    assert response.headers["x-request-id"] == "trace-12345"
    entry = json.loads(caplog.records[-1].message)
    assert (entry["request_id"], entry["status"]) == ("trace-12345", 200)
    assert "confidential" not in caplog.text and PASSWORDS["reviewer"] not in caplog.text


def test_health_checks_when_the_database_is_down():
    pool = db.app_pool("postgresql://nobody@127.0.0.1:1/none?connect_timeout=1")
    pool.timeout = 0.5
    with TestClient(create_app(pool, allowed_hosts=["testserver"])) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 503


def test_metrics_need_their_token_and_do_not_leak_paths(client_for, monkeypatch):
    client = client_for("reviewer")
    assert client.get("/metrics").status_code == 404  # off unless configured
    monkeypatch.setenv("PAYGUARD_METRICS_TOKEN", "secret-token")
    assert client.get("/metrics").status_code == 401
    client.get("/api/cases/999999")
    client.get("/made-up-path")
    text = client.get("/metrics", headers={"Authorization": "Bearer secret-token"}).text
    assert 'payguard_requests_total{method="GET",route="/api/cases/{case_id}",status="404"} 1.0' in text
    assert "cases/999999" not in text and "made-up" not in text


def test_the_web_login_works_and_holds_no_owner_rights(url):
    db.create_web_login(url, "a-long-test-password")
    db.create_web_login(url, "another-test-password")  # repeating it changes the password
    web = psycopg.conninfo.make_conninfo(url, user="payguard_web", password="another-test-password")
    with TestClient(create_app(db.app_pool(web), secure_cookies=False, allowed_hosts=["testserver"])) as client:
        client.post("/api/login", json={"username": "reviewer", "password": PASSWORDS["reviewer"]})
        assert decide(client, case_id(client)).status_code == 200
    for sql in ("DELETE FROM audit_log", "DROP TABLE account", "UPDATE account SET role = 'lead'", "SET ROLE postgres"):
        with psycopg.connect(web) as con, pytest.raises(psycopg.errors.InsufficientPrivilege):
            con.execute(sql)


def test_backup_restores_and_leaves_no_trial_database(client_for, url, tmp_path):
    client = client_for("reviewer")
    decide(client, case_id(client), "problem")
    path, _ = backup.back_up(url, tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == [path.name]
    with psycopg.connect(url) as con:
        assert con.execute("SELECT count(*) FROM pg_database WHERE datname LIKE 'payguard_restore%'").fetchone() == (0,)


def test_backup_is_rejected_if_the_restore_differs(url, tmp_path, monkeypatch):
    answers = iter([{"a": 1}, {"a": 2}, {"a": 1}])
    monkeypatch.setattr(backup, "fingerprint", lambda _: next(answers))
    with pytest.raises(SystemExit, match="differs"):
        backup.back_up(url, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_migrations_upgrade_an_older_database_and_keep_its_data(url):
    with psycopg.connect(url) as con:  # as it was before versions were recorded
        con.execute("DROP TABLE schema_version")
        con.execute("DROP INDEX review_case_progress")
    assert db.migrate(url) == [2]
    assert db.migrate(url) == []
    with psycopg.connect(url) as con:
        assert con.execute("SELECT count(*) FROM review_case").fetchone() == (2,)
