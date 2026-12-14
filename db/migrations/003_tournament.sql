-- Tournament data loop: tag every match (live demo vs headless league game), track
-- accepted strategy versions, and group games into tournaments and rounds.
-- Existing matches were written by the live sink, so they default to kind 'live'.
-- Nothing here holds code, prompts or strategy text; upload_hash is a version hash
-- that never leaves the full database (arena_public.db has no hash columns).

ALTER TABLE matches ADD COLUMN kind TEXT NOT NULL DEFAULT 'live'
  CHECK (kind IN ('live', 'headless'));
ALTER TABLE matches ADD COLUMN tournament_id TEXT NOT NULL DEFAULT 'default';
ALTER TABLE matches ADD COLUMN job_id TEXT;
ALTER TABLE matches ADD COLUMN pairing_id TEXT;
ALTER TABLE matches ADD COLUMN ended_by TEXT
  CHECK (ended_by IS NULL OR ended_by IN ('win', 'cap'));
ALTER TABLE matches ADD COLUMN ingested_at TEXT;

CREATE INDEX matches_kind_tournament ON matches(kind, tournament_id, status);
CREATE UNIQUE INDEX matches_job_uniq ON matches(job_id) WHERE job_id IS NOT NULL;

-- One row per accepted bot. version_no is the public name ("rome v4"); version 0 is
-- the starter bot and has no row.
CREATE TABLE strategy_versions (
  team_slug TEXT NOT NULL,
  version_no INTEGER NOT NULL CHECK (version_no >= 1),
  upload_hash TEXT NOT NULL UNIQUE,
  accepted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  source TEXT NOT NULL CHECK (source IN ('linear', 'zip', 'meta')),
  quicktest_json TEXT CHECK (quicktest_json IS NULL OR json_valid(quicktest_json)),
  PRIMARY KEY (team_slug, version_no)
) STRICT;

CREATE TABLE tournaments (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'running', 'ended')),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  started_at TEXT,
  ended_at TEXT,
  settings_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(settings_json))
) STRICT;

CREATE TABLE tournament_rounds (
  tournament_id TEXT NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
  n INTEGER NOT NULL CHECK (n >= 1),
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
  opened_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  closed_at TEXT,
  PRIMARY KEY (tournament_id, n)
) STRICT;

-- Standings settings live in league_state so Mason can tune them without code.
INSERT INTO league_state (key, value) VALUES ('standings_quota', '4');
INSERT INTO league_state (key, value) VALUES ('standings_shrink', '2');
INSERT INTO league_state (key, value) VALUES ('public_revision', '0');
