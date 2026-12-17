-- The main standings metrics (Mason, Dec 17): per team (nation slot), per match and summed over the
-- tournament: infantry killed, civilians killed, civic centres destroyed, and rounds won (result = 'win').
-- From the engine's StatisticsTracker per-class counters (Infantry, CivCentre; civilians = unit kills that
-- are not infantry, cavalry, siege or ships), filled from the snapshot death ledger where the engine gave
-- none. NULL = not measured (older history).

ALTER TABLE team_match_results ADD COLUMN infantry_killed INTEGER;
ALTER TABLE team_match_results ADD COLUMN civilians_killed INTEGER;
ALTER TABLE team_match_results ADD COLUMN civic_centres_destroyed INTEGER;

-- Standings per team = nation slot, people on it or not (house starter slots too). workshop_team_id is
-- the newest team of people that played the slot (NULL if nobody joined it). Display order: the main
-- metrics, then points as the tiebreak.
DROP VIEW IF EXISTS tournament_standings;
CREATE VIEW tournament_standings AS
SELECT
  r.tournament_id,
  r.kind,
  r.slot,
  MAX(r.workshop_team_id) AS workshop_team_id,
  SUM(r.infantry_killed) AS infantry_killed,
  SUM(r.civilians_killed) AS civilians_killed,
  SUM(r.civic_centres_destroyed) AS civic_centres_destroyed,
  SUM(r.result = 'win') AS rounds_won,
  COUNT(*) AS matches,
  SUM(r.result = 'win') AS wins,
  SUM(r.points) AS points,
  ROUND(AVG(r.placement), 2) AS average_placement,
  ROUND(AVG(r.score), 3) AS average_score,
  SUM(r.units_killed) AS units_killed,
  SUM(r.units_lost) AS units_lost,
  SUM(r.buildings_destroyed) AS buildings_destroyed,
  SUM(r.buildings_lost) AS buildings_lost,
  SUM(r.units_trained) AS units_trained,
  SUM(r.buildings_built) AS buildings_built,
  SUM(r.food_gathered) AS food_gathered,
  SUM(r.wood_gathered) AS wood_gathered,
  SUM(r.stone_gathered) AS stone_gathered,
  SUM(r.metal_gathered) AS metal_gathered,
  SUM(r.food_spent) + SUM(r.wood_spent) + SUM(r.stone_spent) + SUM(r.metal_spent) AS resources_spent,
  MAX(r.peak_population) AS peak_population
FROM team_match_results r
WHERE r.tournament_id IS NOT NULL
GROUP BY r.tournament_id, r.kind, r.slot;
