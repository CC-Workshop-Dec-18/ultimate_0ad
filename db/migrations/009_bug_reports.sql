-- Bug reports from participants (/report, POST /api/report). Every report is stored here first, so none is
-- lost; a background sender then files it as an issue in the 'CC Workshop Dec 18' Linear workspace and
-- writes the Linear id and URL back. status: queued (not sent yet, retried every minute) or sent.
CREATE TABLE IF NOT EXISTS bug_reports (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT NOT NULL,
  what_happened TEXT NOT NULL,
  expected TEXT NOT NULL DEFAULT '',
  page TEXT NOT NULL DEFAULT '',
  reporter_name TEXT NOT NULL DEFAULT '',
  team_slug TEXT NOT NULL DEFAULT '',
  user_agent TEXT NOT NULL DEFAULT '',
  device TEXT NOT NULL DEFAULT '',
  screenshot BLOB,
  screenshot_type TEXT,
  match_id TEXT,
  round INTEGER,
  game_time_s REAL,
  status TEXT NOT NULL DEFAULT 'queued',
  attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT NOT NULL DEFAULT '',
  last_attempt_at TEXT,
  sent_at TEXT,
  linear_issue_id TEXT,
  linear_identifier TEXT,
  linear_url TEXT
);
CREATE INDEX IF NOT EXISTS bug_reports_status ON bug_reports(status, id);
