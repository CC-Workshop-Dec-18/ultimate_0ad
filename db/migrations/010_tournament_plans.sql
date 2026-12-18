-- The tournament maker (docs/TOURNAMENT.md): each tournament the organiser sets up on the admin page's
-- Tournament tab. The plan is saved here when it is made (so it survives a restart) and applied at
-- Start; the env file (ARENA_ROUNDS, ARENA_MATCH_MIN, ARENA_REVIEW_MIN, ...) only gives the form's
-- defaults. The milestones mark the workflow steps: started, finished, archived (zip downloaded),
-- cleared (the people emptied for the next group). Results stay in the history tables.
CREATE TABLE IF NOT EXISTS tournament_plans (
  id TEXT PRIMARY KEY,                -- the tournament id (T20261218-101500), also in match/round tables
  created_at TEXT NOT NULL,
  teams_json TEXT NOT NULL,           -- the nations that play, in slot order: ["rome", "athens"]
  rounds INTEGER NOT NULL,
  match_min REAL NOT NULL,            -- match time cap, unpaused wall minutes (sent to the runner each match)
  review_min REAL NOT NULL,
  empty_slots TEXT NOT NULL,          -- 'starter' (a house bot plays) or 'sit_out'
  team_size INTEGER NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  archived_at TEXT,
  cleared_at TEXT
);
CREATE INDEX IF NOT EXISTS tournament_plans_created ON tournament_plans(created_at);
