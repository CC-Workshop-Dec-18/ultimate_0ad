-- A tournament has a name (FLOW-2, Mason Dec 17: "Our First Tournament"), given on the admin page's Create step.
-- It is stored with the plan and in the tournaments row at creation, so the history sink's placeholder name
-- (written at the first match, ON CONFLICT DO NOTHING) never replaces it. '' = a plan made before names.
ALTER TABLE tournament_plans ADD COLUMN name TEXT NOT NULL DEFAULT '';
