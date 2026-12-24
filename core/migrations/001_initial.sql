-- Schema version 1. Never edit this file after release: add 002_*.sql, 003_*.sql ... for later changes.
CREATE TABLE employees (
    id            TEXT PRIMARY KEY,                       -- Slack member ID
    name          TEXT NOT NULL,
    email         TEXT NOT NULL DEFAULT '',
    team          TEXT NOT NULL DEFAULT '',
    username      TEXT UNIQUE COLLATE NOCASE,             -- web login (managers only)
    password_hash TEXT,
    is_manager    INTEGER NOT NULL DEFAULT 0 CHECK (is_manager IN (0, 1)),
    active        INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at    TEXT NOT NULL
);

CREATE TABLE projects (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    description TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'active',
    created_at  TEXT NOT NULL
);

CREATE TABLE assignments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id  INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    employee_id TEXT NOT NULL REFERENCES employees(id),
    title       TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    due_date    TEXT,                                     -- YYYY-MM-DD
    priority    TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('low','medium','high','urgent')),
    status      TEXT NOT NULL DEFAULT 'todo'   CHECK (status IN ('todo','in_progress','blocked','done')),
    progress    INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    created_by  TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX idx_assignments_employee ON assignments(employee_id, status);
CREATE INDEX idx_assignments_project  ON assignments(project_id);
CREATE INDEX idx_assignments_due      ON assignments(due_date);

CREATE TABLE assignment_events (                          -- history of progress / status changes and notes
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id INTEGER NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
    at            TEXT NOT NULL,
    by            TEXT NOT NULL DEFAULT '',
    old_status    TEXT NOT NULL,
    new_status    TEXT NOT NULL,
    old_progress  INTEGER NOT NULL,
    new_progress  INTEGER NOT NULL,
    note          TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_events_assignment ON assignment_events(assignment_id, id);

CREATE TABLE daily_updates (                              -- exactly one per person per day
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id      TEXT NOT NULL REFERENCES employees(id),
    day              TEXT NOT NULL,                       -- YYYY-MM-DD
    yesterday        TEXT NOT NULL,
    today            TEXT NOT NULL,
    blockers         TEXT NOT NULL DEFAULT '',
    blocker_severity TEXT NOT NULL DEFAULT '' CHECK (blocker_severity IN ('','low','medium','high')),
    created_at       TEXT NOT NULL,                       -- first submission
    saved_at         TEXT NOT NULL,                       -- last edit
    UNIQUE (employee_id, day)
);
CREATE INDEX idx_updates_day ON daily_updates(day);

CREATE TABLE update_assignments (                         -- which assigned tasks the person said they work on
    update_id     INTEGER NOT NULL REFERENCES daily_updates(id) ON DELETE CASCADE,
    assignment_id INTEGER NOT NULL REFERENCES assignments(id)   ON DELETE CASCADE,
    PRIMARY KEY (update_id, assignment_id)
);

CREATE TABLE blockers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    update_id   INTEGER REFERENCES daily_updates(id) ON DELETE SET NULL,
    employee_id TEXT NOT NULL REFERENCES employees(id),
    day         TEXT NOT NULL,
    text        TEXT NOT NULL,
    severity    TEXT NOT NULL DEFAULT 'medium' CHECK (severity IN ('low','medium','high')),
    resolved    INTEGER NOT NULL DEFAULT 0 CHECK (resolved IN (0, 1)),
    resolved_by TEXT NOT NULL DEFAULT '',
    resolved_at TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX idx_blockers_open ON blockers(resolved, day);
