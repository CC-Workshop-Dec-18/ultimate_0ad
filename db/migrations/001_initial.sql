-- Arena schema (SPEC 4.5, 4.6). Applied by `arena db migrate`.
-- WAL/foreign_keys/busy_timeout are set on every connection in arena.db.connect;
-- they are not durable in this file.
-- schema_migrations is owned by the migrator, not this file.

CREATE TABLE matches (
  id TEXT PRIMARY KEY,                          -- e.g. "A"
  status TEXT NOT NULL CHECK (status IN ('lobby', 'running', 'ended')),
  map TEXT,
  size INTEGER,
  seed INTEGER,
  speed REAL,
  started_at TEXT,
  ended_at TEXT,
  winner_team TEXT,                             -- team slug
  -- 0 A.D. engine replay: POST /reset?saveReplay then copy the replay dir here
  engine_replay_path TEXT,
  engine_replay_sha256 TEXT,
  engine_replay_bytes INTEGER,
  reset_payload_json TEXT CHECK (reset_payload_json IS NULL OR json_valid(reset_payload_json)),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

CREATE TABLE teams (
  id INTEGER PRIMARY KEY,
  slug TEXT NOT NULL,
  name TEXT NOT NULL,
  color TEXT,
  civ TEXT,
  match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  player_id INTEGER NOT NULL,
  key_hash TEXT,                                -- hash of the team key; never the raw key
  repo_url TEXT,
  linear_team_key TEXT,
  UNIQUE (match_id, slug),
  UNIQUE (match_id, player_id)
) STRICT;

CREATE TABLE members (
  id INTEGER PRIMARY KEY,
  team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  github_login TEXT
) STRICT;

CREATE TABLE bot_versions (
  id INTEGER PRIMARY KEY,
  team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  git_sha TEXT NOT NULL,
  loaded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  status TEXT NOT NULL CHECK (status IN ('live', 'benched', 'rejected')),
  error TEXT
) STRICT;

CREATE UNIQUE INDEX bot_versions_one_live
  ON bot_versions(team_id) WHERE status = 'live';

CREATE INDEX bot_versions_team_loaded
  ON bot_versions(team_id, loaded_at);

-- SPEC 4.5: {id, match, t_game, t_wall, team, kind, text, data_json}
CREATE TABLE events (
  id INTEGER PRIMARY KEY,
  match TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  t_game REAL NOT NULL,
  t_wall TEXT NOT NULL,
  team TEXT,                                    -- team slug; NULL = global / spectator
  kind TEXT NOT NULL CHECK (kind IN (
    'runner', 'bot', 'game', 'diplomacy', 'github', 'linear', 'admin'
  )),
  text TEXT NOT NULL,
  data_json TEXT CHECK (data_json IS NULL OR json_valid(data_json))
) STRICT;

CREATE INDEX events_match_t ON events(match, t_game, id);
CREATE INDEX events_match_kind ON events(match, kind);

-- team_id NULL = spectator snapshot (full unfogged state)
CREATE TABLE snapshots (
  id INTEGER PRIMARY KEY,
  match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  t_game REAL NOT NULL,
  team_id INTEGER REFERENCES teams(id) ON DELETE CASCADE,
  json TEXT NOT NULL CHECK (json_valid(json))
) STRICT;

CREATE UNIQUE INDEX snapshots_team_uniq
  ON snapshots(match_id, t_game, team_id) WHERE team_id IS NOT NULL;
CREATE UNIQUE INDEX snapshots_spectator_uniq
  ON snapshots(match_id, t_game) WHERE team_id IS NULL;
CREATE INDEX snapshots_match_t ON snapshots(match_id, t_game);

CREATE TABLE stats (
  id INTEGER PRIMARY KEY,
  match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  t_game REAL NOT NULL,
  team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  json TEXT NOT NULL CHECK (json_valid(json)),
  UNIQUE (match_id, t_game, team_id)
) STRICT;

CREATE INDEX stats_match_t ON stats(match_id, t_game);

-- Sampled bot orders (debug). One row per decision tick per team.
CREATE TABLE orders_log (
  id INTEGER PRIMARY KEY,
  match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  step INTEGER NOT NULL,
  team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  json TEXT NOT NULL CHECK (json_valid(json))
) STRICT;

CREATE INDEX orders_log_match_step ON orders_log(match_id, step);

CREATE TABLE prs (
  team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  number INTEGER NOT NULL,
  title TEXT,
  author TEXT,
  state TEXT,
  check_state TEXT,
  merged_at TEXT,
  linear_issue TEXT,
  PRIMARY KEY (team_id, number)
) STRICT;

CREATE TABLE issues (
  team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  identifier TEXT NOT NULL,
  title TEXT,
  state TEXT,
  updated_at TEXT,
  PRIMARY KEY (team_id, identifier)
) STRICT;
