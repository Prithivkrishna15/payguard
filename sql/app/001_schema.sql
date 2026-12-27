-- PostgreSQL schema for the review application. Run once, by the database owner.
-- The application runs as payguard_app, which can do only what is granted below.
CREATE TABLE ranking_policy (
    version     INTEGER PRIMARY KEY,
    description TEXT    NOT NULL,
    capacity    INTEGER NOT NULL CHECK (capacity > 0)
);

CREATE TABLE queue_day (
    day                 DATE PRIMARY KEY,
    policy_version      INTEGER NOT NULL REFERENCES ranking_policy,
    candidates          INTEGER NOT NULL,           -- items received that day
    expected_share      DOUBLE PRECISION NOT NULL,  -- of estimated at-risk value covered by the queue
    published_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE review_case (
    case_id     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    day         DATE NOT NULL REFERENCES queue_day,
    lane        TEXT NOT NULL CHECK (lane IN ('risk', 'control')),
    rank        INTEGER NOT NULL,
    item_key    TEXT NOT NULL,
    as_of       TIMESTAMPTZ NOT NULL,       -- nothing learned after this is shown before a decision
    priority    DOUBLE PRECISION NOT NULL,
    order_value DOUBLE PRECISION NOT NULL,
    item        JSONB NOT NULL,
    reason      JSONB NOT NULL,
    actual      BOOLEAN,                    -- what history shows; revealed only after a decision
    status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'waiting', 'problem', 'no_problem')),
    version     INTEGER NOT NULL DEFAULT 1, -- stops two reviewers overwriting each other
    UNIQUE (day, lane, item_key),
    UNIQUE (day, lane, rank)
);

CREATE TABLE item_event (
    event_id  TEXT PRIMARY KEY,
    item_key  TEXT NOT NULL,
    event_seq INTEGER NOT NULL,
    activity  TEXT NOT NULL,
    event_ts  TIMESTAMPTZ NOT NULL,
    known_at  TIMESTAMPTZ,                  -- when the company could see it; NULL = never recorded
    user_id   TEXT NOT NULL
);
CREATE INDEX ON item_event (item_key, event_seq);

CREATE TABLE item_alert (
    rule_id     TEXT NOT NULL,
    item_key    TEXT NOT NULL,
    severity    TEXT NOT NULL,
    title       TEXT NOT NULL,
    innocent_explanation TEXT NOT NULL,
    known_at    TIMESTAMPTZ NOT NULL,
    trigger_ids TEXT[] NOT NULL CHECK (cardinality(trigger_ids) > 0),
    PRIMARY KEY (item_key, rule_id)
);

CREATE TABLE account (
    username      TEXT PRIMARY KEY,
    role          TEXT NOT NULL CHECK (role IN ('auditor', 'reviewer', 'lead')),
    password_hash TEXT NOT NULL,
    failed_logins INTEGER NOT NULL DEFAULT 0,
    locked_until  TIMESTAMPTZ
);

CREATE TABLE session (
    token_hash TEXT PRIMARY KEY,            -- the token itself is never stored
    username   TEXT NOT NULL REFERENCES account ON DELETE CASCADE,
    expires_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE audit_log (
    entry_id   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor      TEXT NOT NULL,
    action     TEXT NOT NULL,
    case_id    BIGINT REFERENCES review_case,
    detail     JSONB NOT NULL DEFAULT '{}',
    request_id TEXT NOT NULL
);
CREATE INDEX ON audit_log (case_id, entry_id);

-- Append-only for everyone, including the owner, unless the trigger itself is dropped.
CREATE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS
$$ BEGIN RAISE EXCEPTION 'audit_log is append-only'; END $$;
CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION refuse_change();

DO $$ BEGIN
    CREATE ROLE payguard_app NOLOGIN;
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
GRANT USAGE ON SCHEMA public TO payguard_app;
GRANT SELECT ON ranking_policy, queue_day, review_case, item_event, item_alert, account, session, audit_log
    TO payguard_app;
GRANT UPDATE (status, version) ON review_case TO payguard_app;
GRANT UPDATE (failed_logins, locked_until) ON account TO payguard_app;
GRANT INSERT, DELETE ON session TO payguard_app;
GRANT INSERT (actor, action, case_id, detail, request_id) ON audit_log TO payguard_app;
