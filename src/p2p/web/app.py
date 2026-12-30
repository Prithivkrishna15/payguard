"""Review queue API and screen.

Roles: auditor reads; reviewer also decides; lead can also reopen a decision.
"""

import json
import logging
import os
import re
import time
import uuid
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg_pool import ConnectionPool, PoolTimeout
from pydantic import BaseModel, Field, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from p2p import accounts
from p2p.web.limits import RateLimit, forwarded, visitor
from p2p.web.metrics import Metrics

STATIC = Path(__file__).parent / "static"
COOKIE = "payguard_session"
CLOSED = ("problem", "no_problem")
TEXT = r"^[^\x00]*$"  # PostgreSQL cannot store the zero character
log = logging.getLogger("payguard")


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=64, pattern=TEXT)
    password: str = Field(min_length=1, max_length=256)


class Decision(BaseModel):
    outcome: Literal["problem", "no_problem", "waiting"]
    note: str = Field(default="", max_length=1000, pattern=TEXT)
    version: int = Field(ge=1, description="The case version you were looking at")

    @model_validator(mode="after")
    def explain(self):
        self.note = self.note.strip()
        if self.outcome != "no_problem" and len(self.note) < 5:
            raise ValueError("Add a short note saying what you found or need")
        return self


class Reopen(BaseModel):
    note: str = Field(min_length=5, max_length=1000, pattern=TEXT)
    version: int = Field(ge=1)


class Json(Response):
    """Plain JSON. Our rows are already simple values, so FastAPI's slower general conversion is skipped."""

    media_type = "application/json"

    def render(self, content) -> bytes:
        return json.dumps(content, default=lambda v: v.isoformat(), ensure_ascii=False, separators=(",", ":")).encode()


def connection(request: Request) -> Iterator[psycopg.Connection]:
    with request.app.state.pool.connection() as con:  # commits on success, rolls back on error
        yield con


Db = Annotated[psycopg.Connection, Depends(connection, scope="function")]


def signed_in(request: Request, con: Db) -> dict:
    token = request.cookies.get(COOKIE)
    user = token and con.execute(
        "SELECT username, role FROM session JOIN account USING (username) WHERE token_hash = %s AND expires_at > now()",
        [accounts.token_hash(token)],
    ).fetchone()
    if not user:
        raise HTTPException(401, "Please sign in")
    return user


User = Annotated[dict, Depends(signed_in)]


def require(user: dict, *roles: str) -> None:
    if user["role"] not in roles:
        raise HTTPException(403, "Your role does not allow this")


def audit(con, request: Request, actor: str, action: str, case_id: int | None = None, **detail) -> None:
    con.execute(
        "INSERT INTO audit_log (actor, action, case_id, detail, request_id) VALUES (%s, %s, %s, %s, %s)",
        [actor, action, case_id, json.dumps(detail), request.state.request_id],
    )


def change_status(con, case_id: int, version: int, allowed: tuple, status: str) -> None:
    """Move a case on, only if nobody has changed it since the caller read it."""
    changed = con.execute(
        "UPDATE review_case SET status = %s, version = version + 1 "
        "WHERE case_id = %s AND version = %s AND status = ANY(%s) RETURNING case_id",
        [status, case_id, version, list(allowed)],
    ).fetchone()
    if not changed:
        if not con.execute("SELECT 1 FROM review_case WHERE case_id = %s", [case_id]).fetchone():
            raise HTTPException(404, "No such case")
        raise HTTPException(409, "Someone else has updated this case. Reload it to see the change.")


def create_app(pool: ConnectionPool, secure_cookies: bool = True, allowed_hosts: list[str] | None = None,
               proxies: int = 0, demo_account: str | None = None, sign_ins_per_minute: float = 10) -> FastAPI:
    sign_in_limit = RateLimit(sign_ins_per_minute, burst=10)

    def limit_sign_ins(request: Request) -> None:
        if not sign_in_limit.allow(visitor(request, proxies)):
            raise HTTPException(429, "Too many sign-in attempts. Please wait a minute.", {"Retry-After": "60"})

    def set_session(response: Response, token: str) -> None:
        response.set_cookie(COOKIE, token, max_age=accounts.SESSION_HOURS * 3600, httponly=True,
                            samesite="strict", secure=secure_cookies)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool.open()
        yield
        pool.close()

    app = FastAPI(title="PayGuard review queue", version="1.0", lifespan=lifespan)
    app.state.pool = pool
    metrics = Metrics(app, pool)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        started = time.perf_counter()
        supplied = request.headers.get("x-request-id", "")
        request.state.request_id = supplied if re.fullmatch(r"[\w-]{8,64}", supplied) else uuid.uuid4().hex
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).netloc != request.headers.get("host"):
            response: Response = JSONResponse({"detail": "Cross-site request refused"}, 403)
        else:
            try:
                response = await call_next(request)
            except (PoolTimeout, psycopg.OperationalError):
                log.exception("database unavailable")
                response = JSONResponse({"detail": "The database is not available. Try again shortly."}, 503)
            except Exception:
                log.exception("request %s failed", request.state.request_id)
                response = JSONResponse({"detail": "Something went wrong. Nothing was saved."}, 500)
        headers = response.headers
        headers["X-Request-ID"] = request.state.request_id
        headers["X-Content-Type-Options"] = "nosniff"
        headers["Referrer-Policy"] = "same-origin"
        if request.url.path.startswith("/api"):
            headers["Cache-Control"] = "no-store"
        if request.url.path != "/docs":  # the API reference page loads its viewer from a CDN
            headers["Content-Security-Policy"] = (
                "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
            )
        seconds = time.perf_counter() - started
        metrics.record(request, response.status_code, seconds)
        log.info(json.dumps({
            "request_id": request.state.request_id, "method": request.method, "path": request.url.path,
            "status": response.status_code, "ms": round(seconds * 1000, 1), "proxies": len(forwarded(request)),
        }))
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts or ["localhost", "127.0.0.1"])

    @app.get("/healthz", tags=["health"])
    def healthy():
        """The process is running."""
        return {"status": "ok"}

    @app.get("/readyz", tags=["health"])
    def ready(con: Db):
        """The database answers and has a published queue."""
        latest = con.execute("SELECT max(day) AS day FROM queue_day").fetchone()["day"]
        if latest is None:
            raise HTTPException(503, "No queue has been published")
        return {"status": "ok", "latest_day": latest}

    @app.get("/api/demo", tags=["account"])
    def demo_available():
        """Whether visitors may look around without an account."""
        return {"available": demo_account is not None}

    @app.post("/api/demo", tags=["account"], dependencies=[Depends(limit_sign_ins)])
    def start_demo(response: Response, con: Db):
        """Sign in as the read-only visitor. Not written to the audit log, because anyone can repeat it."""
        token = accounts.start_demo(con, demo_account) if demo_account else None
        if not token:
            raise HTTPException(404, "The demo is not switched on")
        set_session(response, token)
        return {"username": demo_account, "role": "auditor"}

    @app.post("/api/login", tags=["account"], dependencies=[Depends(limit_sign_ins)])
    def log_in(body: Login, request: Request, response: Response):
        # Uses its own connection so that a failed attempt is saved, not rolled back.
        with pool.connection() as con:
            result, record = accounts.log_in(con, body.username, body.password)
            if record:
                audit(con, request, body.username, "signed in" if result else "sign-in failed")
        if not result:
            raise HTTPException(401, "Wrong username or password, or too many attempts. Try again later.")
        token, role = result
        set_session(response, token)
        return {"username": body.username, "role": role}

    @app.post("/api/logout", status_code=204, tags=["account"])
    def log_out(request: Request, response: Response, con: Db, user: User):
        con.execute("DELETE FROM session WHERE token_hash = %s", [accounts.token_hash(request.cookies[COOKIE])])
        if user["username"] != demo_account:
            audit(con, request, user["username"], "signed out")
        response.delete_cookie(COOKIE)

    @app.get("/api/me", tags=["account"])
    def me(user: User):
        return user

    @app.get("/api/days", tags=["queue"])
    def days(con: Db, user: User):
        """Published days with progress."""
        return Json(con.execute(
            "SELECT day, candidates, expected_share, policy_version, count(status) AS cases, "
            "count(*) FILTER (WHERE status = 'open') AS open, count(*) FILTER (WHERE status = 'waiting') AS waiting, "
            "count(*) FILTER (WHERE status IN ('problem', 'no_problem')) AS decided "
            "FROM queue_day LEFT JOIN review_case USING (day) GROUP BY day ORDER BY day"
        ).fetchall())

    @app.get("/api/queue/{day}", tags=["queue"])
    def queue(day: date, con: Db, user: User):
        """The day's cases in review order. Control alerts come first."""
        found = con.execute(
            "SELECT q.*, p.description AS policy FROM queue_day q JOIN ranking_policy p ON p.version = q.policy_version "
            "WHERE day = %s", [day],
        ).fetchone()
        if not found:
            raise HTTPException(404, "No queue was published for this day")
        found["cases"] = con.execute(
            "SELECT case_id, lane, rank, item_key, order_value, status, version, item, reason, "
            "(SELECT count(*) FROM item_alert a WHERE a.item_key = c.item_key AND a.known_at < c.as_of) AS alerts "
            "FROM review_case c WHERE day = %s ORDER BY lane, rank", [day],
        ).fetchall()
        return Json(found)

    @app.get("/api/cases/{case_id}", tags=["queue"])
    def case(case_id: int, con: Db, user: User):
        """One case with its evidence. What happened later stays hidden until it is decided."""
        found = con.execute("SELECT * FROM review_case WHERE case_id = %s", [case_id]).fetchone()
        if not found:
            raise HTTPException(404, "No such case")
        actual = found.pop("actual")
        decided = found["status"] in CLOSED
        found["events"] = con.execute(
            "SELECT event_id, activity, event_ts, user_id, coalesce(known_at >= %(as_of)s, true) AS later "
            "FROM item_event WHERE item_key = %(item)s AND (%(all)s OR known_at < %(as_of)s) ORDER BY event_seq",
            {"as_of": found["as_of"], "item": found["item_key"], "all": decided},
        ).fetchall()
        found["alerts"] = con.execute(
            "SELECT rule_id, severity, title, innocent_explanation, known_at, trigger_ids FROM item_alert "
            "WHERE item_key = %s AND known_at < %s ORDER BY severity = 'high' DESC, known_at",
            [found["item_key"], found["as_of"]],
        ).fetchall()
        found["history"] = con.execute(
            "SELECT at, actor, action, detail FROM audit_log WHERE case_id = %s ORDER BY entry_id", [case_id]
        ).fetchall()
        if decided:
            found["needed_manual_unblock"] = actual
        return Json(found)

    @app.post("/api/cases/{case_id}/decision", tags=["queue"])
    def decide(case_id: int, body: Decision, request: Request, con: Db, user: User):
        """Record a decision. Returns 409 if the case changed since you read it."""
        require(user, "reviewer", "lead")
        change_status(con, case_id, body.version, ("open", "waiting"), body.outcome)
        audit(con, request, user["username"], "decision", case_id, outcome=body.outcome, note=body.note)
        return {"status": body.outcome, "version": body.version + 1}

    @app.post("/api/cases/{case_id}/reopen", tags=["queue"])
    def reopen(case_id: int, body: Reopen, request: Request, con: Db, user: User):
        """Undo a decision. The original stays in the audit log."""
        require(user, "lead")
        change_status(con, case_id, body.version, CLOSED, "open")
        audit(con, request, user["username"], "reopened", case_id, note=body.note.strip())
        return {"status": "open", "version": body.version + 1}

    @app.get("/api/audit", tags=["audit"])
    def audit_entries(con: Db, user: User, before: int | None = None, limit: int = 50):
        """Newest first. Pass the last entry_id as `before` for the next page."""
        require(user, "auditor", "lead")
        return Json(con.execute(
            "SELECT l.*, c.item_key FROM audit_log l LEFT JOIN review_case c USING (case_id) "
            "WHERE %(before)s::bigint IS NULL OR entry_id < %(before)s ORDER BY entry_id DESC LIMIT %(limit)s",
            {"before": before, "limit": max(1, min(limit, 200))},
        ).fetchall())

    @app.get("/", include_in_schema=False)
    def screen():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def main() -> None:
    import uvicorn

    from p2p import db

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    url = db.web_dsn()
    if db.is_local():
        db.migrate(url)
    # Render sets its own host name; elsewhere list yours in PAYGUARD_HOSTS.
    hosts = os.environ.get("PAYGUARD_HOSTS") or os.environ.get("RENDER_EXTERNAL_HOSTNAME")
    app = create_app(
        db.app_pool(url), secure_cookies=not db.is_local(), allowed_hosts=hosts.split(",") if hosts else None,
        proxies=int(os.environ.get("PAYGUARD_PROXIES", "0")),
        demo_account=os.environ.get("PAYGUARD_DEMO_ACCOUNT") or None,
    )
    uvicorn.run(app, host=os.environ.get("PAYGUARD_BIND", "127.0.0.1"),
                port=int(os.environ.get("PORT", "8765")), access_log=False, server_header=False,
                timeout_graceful_shutdown=10)


if __name__ == "__main__":
    main()
