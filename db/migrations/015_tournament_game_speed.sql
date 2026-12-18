-- Game speed per tournament (Mason, Dec 18): 1, 2, 4, 8 or 16 (= Max, as fast as the engine holds: about 6x with
-- 8 teams). The web sends it to the runner at EVERY match start (a runner or web restart between rounds lost it).
ALTER TABLE tournament_plans ADD COLUMN game_speed REAL NOT NULL DEFAULT 16;
