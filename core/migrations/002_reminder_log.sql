-- Remembers which reminders/summaries were already sent, so a restart can never message anyone twice.
CREATE TABLE reminder_log (
    employee_id TEXT NOT NULL,
    day         TEXT NOT NULL,                  -- YYYY-MM-DD (organisation time zone)
    kind        TEXT NOT NULL,                  -- reminder | followup | summary
    sent_at     TEXT NOT NULL,
    PRIMARY KEY (employee_id, day, kind)
);
