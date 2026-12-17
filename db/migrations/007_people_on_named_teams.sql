-- Pre-named teams (Mason, Dec 17): the teams ARE the nations (rome, athens, ...). People join a team
-- one by one on /join; everyone on a team shares its key ccworkshop_<slug>.
--
-- workshop_teams keeps one row per nation (name = nation, key_slug = slot = slug), created when its
-- first person joins; its id stays what the stats tables point at, its members_json mirrors the people
-- on it. workshop_people: one row per person. Self-named teams from before this migration are
-- retired (slot freed, removed_at set); their rows and match history are kept.

CREATE TABLE workshop_people (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  name_folded TEXT NOT NULL,                    -- casefolded: unique among people not removed
  team_slug TEXT NOT NULL,                      -- the team (nation slug) they are on now
  joined_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  moved_at TEXT,                                -- last time the admin moved them
  removed_at TEXT                               -- admin removed them; the row stays
) STRICT;

CREATE UNIQUE INDEX workshop_people_name ON workshop_people(name_folded) WHERE removed_at IS NULL;
CREATE INDEX workshop_people_team ON workshop_people(team_slug) WHERE removed_at IS NULL;

UPDATE workshop_teams
SET slot = NULL, removed_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE removed_at IS NULL;
