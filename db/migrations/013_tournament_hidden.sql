-- Archiving a finished tournament on its page (FLOW-2, admin in place) hides it from /tournaments; nothing is
-- deleted (its results, rounds and people stay). Set on the plan and on the tournaments row (a tournament from
-- before the tournament maker has only that). archived_at (010) means something else: its zip was downloaded.
ALTER TABLE tournament_plans ADD COLUMN hidden_at TEXT;
ALTER TABLE tournaments ADD COLUMN hidden_at TEXT;
