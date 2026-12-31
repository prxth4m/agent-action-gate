CREATE TABLE tasks (
    id          uuid PRIMARY KEY,
    token_hash  bytea NOT NULL UNIQUE,
    request     text NOT NULL,
    policy      text,
    tools_json  text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at  timestamptz NOT NULL,
    revoked_at  timestamptz
);

-- JSON is stored as text: it keeps the exact bytes that were hashed, and it can hold "\u0000",
-- which jsonb refuses.
CREATE TABLE calls (
    id             uuid PRIMARY KEY,
    task_id        uuid NOT NULL REFERENCES tasks (id),
    seq            integer NOT NULL,
    tool           text NOT NULL,
    args_json      text NOT NULL,
    masked_json    text NOT NULL,
    origins_json   text NOT NULL,
    result_excerpt text,
    gate_id        uuid NOT NULL,
    forward_state  text NOT NULL CHECK (forward_state IN
        ('blocked', 'waiting', 'approved', 'forwarding', 'done', 'failed', 'not_forwarded', 'unknown')),
    UNIQUE (task_id, seq)
);
CREATE INDEX calls_in_progress ON calls (gate_id)
    WHERE forward_state IN ('waiting', 'approved', 'forwarding');

CREATE TABLE log (
    seq           bigint PRIMARY KEY,
    at            timestamptz NOT NULL,
    kind          text NOT NULL CHECK (kind IN ('decision', 'answer')),
    call_id       uuid NOT NULL REFERENCES calls (id),
    gate_id       uuid NOT NULL,
    verdict       text NOT NULL CHECK (verdict IN ('allow', 'hold', 'block')),
    reason        text NOT NULL,
    shadow        boolean NOT NULL,
    score         double precision,
    model_version text,
    content_hash  bytea NOT NULL,
    prev_hash     bytea NOT NULL,
    hash          bytea NOT NULL,
    UNIQUE (call_id, kind)
);

CREATE TABLE approvals (
    decision_seq bigint PRIMARY KEY REFERENCES log (seq),
    call_id      uuid NOT NULL UNIQUE REFERENCES calls (id),
    deadline     timestamptz NOT NULL,
    answer       text,
    answered_at  timestamptz,
    CHECK ((answer IS NULL) = (answered_at IS NULL))
);
CREATE INDEX approvals_open ON approvals (deadline) WHERE answer IS NULL;

CREATE TABLE gates (
    id         uuid PRIMARY KEY,
    last_seen  timestamptz NOT NULL
);
