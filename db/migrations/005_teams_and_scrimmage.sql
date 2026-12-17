-- Two lanes and teams of people (Dec 18 workshop format).
--
-- 1. matches.kind gains 'scrimmage' (the fast headless practice lane; the projector match is
--    'live'). SQLite cannot change a CHECK in place, so matches is rebuilt; every row is kept.
-- 2. workshop_teams: a team of people who joined on /join. Its id is stable; its key slug is
--    fixed at join (key ccworkshop_<key_slug>); slot is the nation it plays now (NULL = freed).
-- 3. teams.workshop_team_id ties each per-match slot row to the people who played it
--    (NULL = house starter bot or history from before teams existed).
-- 4. team_match_results: one row per slot per ended match, the unit of team statistics.
--    Existing history_results rows are copied in with workshop_team_id NULL: nothing is lost.

PRAGMA foreign_keys = OFF;
BEGIN;

CREATE TABLE matches_rebuilt (
  id TEXT PRIMARY KEY,
  status TEXT NOT NULL CHECK (status IN ('lobby', 'running', 'ended')),
  map TEXT,
  size INTEGER,
  seed INTEGER,
  speed REAL,                                   -- sim speed requested
  started_at TEXT,
  ended_at TEXT,
  winner_team TEXT,                             -- slot slug
  engine_replay_path TEXT,
  engine_replay_sha256 TEXT,
  engine_replay_bytes INTEGER,
  reset_payload_json TEXT CHECK (reset_payload_json IS NULL OR json_valid(reset_payload_json)),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  round INTEGER,
  duration_s REAL,
  kind TEXT NOT NULL DEFAULT 'live' CHECK (kind IN ('live', 'headless', 'scrimmage')),
  tournament_id TEXT NOT NULL DEFAULT 'default',
  job_id TEXT,
  pairing_id TEXT,
  ended_by TEXT CHECK (ended_by IS NULL OR ended_by IN ('win', 'cap')),  -- cap = time limit (timeout)
  ingested_at TEXT,
  measured_speed REAL
) STRICT;

INSERT INTO matches_rebuilt (
  id, status, map, size, seed, speed, started_at, ended_at, winner_team, engine_replay_path,
  engine_replay_sha256, engine_replay_bytes, reset_payload_json, created_at, round, duration_s,
  kind, tournament_id, job_id, pairing_id, ended_by, ingested_at, measured_speed
)
SELECT
  id, status, map, size, seed, speed, started_at, ended_at, winner_team, engine_replay_path,
  engine_replay_sha256, engine_replay_bytes, reset_payload_json, created_at, round, duration_s,
  kind, tournament_id, job_id, pairing_id, ended_by, ingested_at, measured_speed
FROM matches;

DROP TABLE matches;
ALTER TABLE matches_rebuilt RENAME TO matches;
CREATE INDEX matches_kind_tournament ON matches(kind, tournament_id, status);
CREATE UNIQUE INDEX matches_job_uniq ON matches(job_id) WHERE job_id IS NOT NULL;

CREATE TABLE workshop_teams (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  name_folded TEXT NOT NULL,                    -- casefolded name: unique among teams not removed
  members_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(members_json)),
  key_slug TEXT NOT NULL,                       -- the key is ccworkshop_<key_slug>; held while slot is set
  slot TEXT UNIQUE,                             -- nation played now; NULL when freed or removed
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  removed_at TEXT
) STRICT;

CREATE UNIQUE INDEX workshop_teams_name ON workshop_teams(name_folded) WHERE removed_at IS NULL;
CREATE UNIQUE INDEX workshop_teams_key ON workshop_teams(key_slug) WHERE slot IS NOT NULL;

ALTER TABLE teams ADD COLUMN workshop_team_id INTEGER REFERENCES workshop_teams(id);

CREATE TABLE team_match_results (
  match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  slot TEXT NOT NULL,                           -- nation slot played (rome, gaul, ...)
  civ TEXT,                                     -- engine civ code
  workshop_team_id INTEGER REFERENCES workshop_teams(id),  -- NULL = house bot / pre-join history
  kind TEXT NOT NULL,                           -- copy of matches.kind
  bot_sha256 TEXT,                              -- upload hash of the bot that played ('' = starter)
  placement INTEGER NOT NULL,
  result TEXT NOT NULL CHECK (result IN ('win', 'loss', 'eliminated')),
  score REAL NOT NULL,                          -- 1.0 winner .. 0.0 last: share of rivals outlasted
  eliminated_t REAL,                            -- game seconds when eliminated, NULL if not
  ended_at TEXT,
  PRIMARY KEY (match_id, slot)
) STRICT;
CREATE INDEX team_match_results_team ON team_match_results(workshop_team_id, kind);

INSERT INTO team_match_results (match_id, slot, civ, workshop_team_id, kind, bot_sha256, placement, result, score, eliminated_t, ended_at)
SELECT r.match_id, r.slug, r.civ, NULL, m.kind, r.bot_sha, r.placement, r.result,
       CASE WHEN n.teams <= 1 THEN 1.0 ELSE (n.teams - r.placement) * 1.0 / (n.teams - 1) END,
       NULL, m.ended_at
FROM history_results r
JOIN matches m ON m.id = r.match_id
JOIN (SELECT match_id, COUNT(*) AS teams FROM history_results GROUP BY match_id) n ON n.match_id = r.match_id;

COMMIT;
PRAGMA foreign_keys = ON;
