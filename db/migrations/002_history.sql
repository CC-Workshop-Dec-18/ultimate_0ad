-- Match history for retros (round, per-team results, time series, key events).
-- Derived from matches/teams/stats/snapshots/events by arena.history_db.record_match.
-- Nothing here holds code, prompts or strategy text; bot_sha is a version hash only.

ALTER TABLE matches ADD COLUMN round INTEGER;
ALTER TABLE matches ADD COLUMN duration_s REAL;

CREATE TABLE history_results (
  match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  slug TEXT NOT NULL,
  name TEXT NOT NULL,
  color TEXT,
  civ TEXT,
  placement INTEGER NOT NULL,
  result TEXT NOT NULL CHECK (result IN ('win', 'loss', 'eliminated')),
  bot_sha TEXT,
  kills INTEGER NOT NULL,
  losses INTEGER NOT NULL,
  food INTEGER NOT NULL,
  wood INTEGER NOT NULL,
  stone INTEGER NOT NULL,
  metal INTEGER NOT NULL,
  pop_peak INTEGER NOT NULL,
  army_peak INTEGER NOT NULL,
  buildings_peak INTEGER NOT NULL,
  cc_destroyed INTEGER NOT NULL,
  cc_lost INTEGER NOT NULL,
  PRIMARY KEY (match_id, slug)
) STRICT;

CREATE INDEX history_results_slug ON history_results(slug);

CREATE TABLE history_series (
  match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  slug TEXT NOT NULL,
  t_game REAL NOT NULL,
  food INTEGER NOT NULL,
  wood INTEGER NOT NULL,
  stone INTEGER NOT NULL,
  metal INTEGER NOT NULL,
  pop INTEGER NOT NULL,
  army INTEGER NOT NULL,
  buildings INTEGER NOT NULL,
  kills INTEGER NOT NULL,
  losses INTEGER NOT NULL,
  cc_destroyed INTEGER NOT NULL,
  cc_lost INTEGER NOT NULL,
  PRIMARY KEY (match_id, slug, t_game)
) STRICT;

CREATE TABLE history_events (
  id INTEGER PRIMARY KEY,
  match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  t_game REAL NOT NULL,
  team TEXT,
  kind TEXT NOT NULL,
  text TEXT NOT NULL
) STRICT;

CREATE INDEX history_events_match ON history_events(match_id, t_game, id);

-- key/value flags; 'revealed' = '1' after the final retro opens strategies.
CREATE TABLE league_state (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
) STRICT;
