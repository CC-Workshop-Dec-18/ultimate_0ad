-- Arena schema (SPEC 4.6). Applied by `arena db migrate`. WAL is set by the migrator.

CREATE TABLE IF NOT EXISTS matches (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('lobby', 'running', 'ended')),
    map TEXT,
    size INTEGER,
    seed INTEGER,
    speed REAL,
    started_at TEXT,
    ended_at TEXT,
    winner_team TEXT
);

CREATE TABLE IF NOT EXISTS teams (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    color TEXT,
    civ TEXT,
    match_id TEXT REFERENCES matches(id),
    player_id INTEGER,
    key_hash TEXT,
    repo_url TEXT,
    linear_team_key TEXT
);

CREATE TABLE IF NOT EXISTS members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id INTEGER NOT NULL REFERENCES teams(id),
    name TEXT,
    github_login TEXT
);

CREATE TABLE IF NOT EXISTS bot_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id INTEGER NOT NULL REFERENCES teams(id),
    git_sha TEXT NOT NULL,
    loaded_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('live', 'benched', 'rejected')),
    error TEXT
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match TEXT NOT NULL,
    t_game REAL,
    t_wall REAL,
    team TEXT,
    kind TEXT NOT NULL CHECK (kind IN ('runner', 'bot', 'game', 'diplomacy', 'github', 'linear', 'admin')),
    text TEXT NOT NULL,
    data_json TEXT
);

CREATE TABLE IF NOT EXISTS snapshots (
    match_id TEXT NOT NULL,
    t_game REAL NOT NULL,
    team_id INTEGER,
    json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stats (
    match_id TEXT NOT NULL,
    t_game REAL NOT NULL,
    team_id INTEGER,
    json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders_log (
    match_id TEXT NOT NULL,
    step INTEGER NOT NULL,
    team_id INTEGER,
    json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prs (
    team_id INTEGER NOT NULL REFERENCES teams(id),
    number INTEGER NOT NULL,
    title TEXT,
    author TEXT,
    state TEXT,
    check_state TEXT,
    merged_at TEXT,
    linear_issue TEXT
);

CREATE TABLE IF NOT EXISTS issues (
    team_id INTEGER NOT NULL REFERENCES teams(id),
    identifier TEXT NOT NULL,
    title TEXT,
    state TEXT,
    updated_at TEXT
);
