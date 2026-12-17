-- Tournament of rounds (Mason, Dec 18): per team of people, per match and across the tournament.
-- team_match_results (005) gains the engine's end-of-match statistics (StatisticsTracker), the
-- tournament and round it belongs to, and the points it earned. NULL = not measured (history from
-- before this migration, or the engine gave no statistics). Nothing is deleted.

ALTER TABLE team_match_results ADD COLUMN tournament_id TEXT;
ALTER TABLE team_match_results ADD COLUMN round INTEGER;
ALTER TABLE team_match_results ADD COLUMN points INTEGER;            -- placement points: teams - placement + 1
ALTER TABLE team_match_results ADD COLUMN ended_by TEXT;             -- 'win' or 'cap' (time cap: score tiebreak)
ALTER TABLE team_match_results ADD COLUMN units_killed INTEGER;      -- enemy units killed
ALTER TABLE team_match_results ADD COLUMN units_lost INTEGER;
ALTER TABLE team_match_results ADD COLUMN buildings_destroyed INTEGER; -- enemy buildings destroyed
ALTER TABLE team_match_results ADD COLUMN buildings_lost INTEGER;
ALTER TABLE team_match_results ADD COLUMN units_trained INTEGER;
ALTER TABLE team_match_results ADD COLUMN buildings_built INTEGER;
ALTER TABLE team_match_results ADD COLUMN food_gathered INTEGER;
ALTER TABLE team_match_results ADD COLUMN wood_gathered INTEGER;
ALTER TABLE team_match_results ADD COLUMN stone_gathered INTEGER;
ALTER TABLE team_match_results ADD COLUMN metal_gathered INTEGER;
ALTER TABLE team_match_results ADD COLUMN food_spent INTEGER;
ALTER TABLE team_match_results ADD COLUMN wood_spent INTEGER;
ALTER TABLE team_match_results ADD COLUMN stone_spent INTEGER;
ALTER TABLE team_match_results ADD COLUMN metal_spent INTEGER;
ALTER TABLE team_match_results ADD COLUMN peak_population INTEGER;

CREATE INDEX team_match_results_tournament ON team_match_results(tournament_id, workshop_team_id);

-- Cumulative standings per tournament, kind and team of people (house bots excluded).
-- Order for display: points DESC, wins DESC, average_score DESC, units_killed DESC.
CREATE VIEW tournament_standings AS
SELECT
  r.tournament_id,
  r.kind,
  r.workshop_team_id,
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
WHERE r.workshop_team_id IS NOT NULL AND r.tournament_id IS NOT NULL
GROUP BY r.tournament_id, r.kind, r.workshop_team_id;
