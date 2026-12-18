-- When the next round starts (FLOW-2, Mason): 'auto' = by itself when the review ends (as before);
-- 'manual' = the review waits for the admin's 'Start round N'. Round 1 is always started with 'Start tournament'.
ALTER TABLE tournament_plans ADD COLUMN next_round TEXT NOT NULL DEFAULT 'auto';
