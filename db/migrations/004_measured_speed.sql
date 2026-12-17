-- matches.speed is the sim speed the admin requested (updated when it changes mid-match).
-- measured_speed is what the engine actually sustained: game seconds / unpaused wall seconds.
ALTER TABLE matches ADD COLUMN measured_speed REAL;
