-- Membership belongs to a tournament (FLOW.md, Mason Dec 17): a person joins a team IN a tournament, and the
-- same name can join the next one. tournament_id is the tournament maker's plan id (tournament_plans.id,
-- e.g. T20261218-101500); '' = joined before any tournament existed. People already on a team belong to the
-- newest plan, else the newest tournament, so nobody already joined loses their team.

ALTER TABLE workshop_people ADD COLUMN tournament_id TEXT NOT NULL DEFAULT '';

UPDATE workshop_people
SET tournament_id = COALESCE(
  (SELECT id FROM tournament_plans ORDER BY created_at DESC, id DESC LIMIT 1),
  (SELECT id FROM tournaments ORDER BY created_at DESC, id DESC LIMIT 1),
  '');

DROP INDEX IF EXISTS workshop_people_name;
CREATE UNIQUE INDEX workshop_people_name ON workshop_people(tournament_id, name_folded) WHERE removed_at IS NULL;
DROP INDEX IF EXISTS workshop_people_team;
CREATE INDEX workshop_people_team ON workshop_people(tournament_id, team_slug) WHERE removed_at IS NULL;
