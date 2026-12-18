# Running a tournament

How a tournament goes from an empty arena to final standings, and which page does each step.
Organisers do everything from the admin page (`/admin/<admin key>`, tabs **Admin · Rounds · Tournament**).
Participants only ever use the front page (the leaderboard), `/join` (name, tournament, team) and their tournament team page `/tournaments/<id>/team/<slug>`, plus `/live` during a match.

[← Back to the README](../README.md)

## 1. The organiser's workflow

```mermaid
flowchart TD
    A[Set up<br/>Tournament tab → New tournament:<br/>teams, rounds, match and review minutes,<br/>empty slots: house bot or sit out] --> B[Open the doors<br/>show the Join QR code]
    B --> C[People join<br/>/join → a team page each]
    C --> D[Teams send round 1 prompts<br/>engineers build and test the bots]
    D --> E{Every team ready?<br/>Admin → engineers panel}
    E -- not yet --> D
    E -- yes, or time's up --> F[Start<br/>Tournament tab → Start]
    F --> G[Match N<br/>about 5 min, fog on]
    G --> H[Review N<br/>about 5 min, everything revealed]
    H --> I{Last round?}
    I -- no --> G
    I -- yes --> J[Finished<br/>final standings]
    J --> K[Archive<br/>every round on git branch<br/>tournament/&lt;id&gt;/round-&lt;N&gt;,<br/>download the tournament zip]
    K --> L{Another group?}
    L -- yes --> M[Clear people<br/>Tournament tab → Clear teams:<br/>empties the teams; results stay in history]
    M --> A
    L -- no --> N[Done]
```

During a match or a review the organiser can **Pause / Resume**, **Extend** the review, start the
**Next match now**, or **End** the tournament early. The admin page shows only the buttons the current
stage allows.

## 2. The tournament's stages

```mermaid
stateDiagram-v2
    [*] --> Setup
    Setup --> Setup: edit teams, rounds, times\nclear teams
    Setup --> Match: Start (round 1)
    Match --> Review: match ends\n(conquest or time cap)
    Review --> Match: review timer ends\nor Next match now
    Review --> Finished: after the last round
    Match --> Finished: End
    Review --> Finished: End
    Match --> Match: Pause / Resume
    Review --> Review: Pause / Resume / Extend
    Finished --> Setup: New tournament
    Finished --> [*]
```

| Stage | /live and the projector | Team page | Round pages |
|---|---|---|---|
| Setup | waiting for round 1 | join, send the round 1 prompt | none yet |
| Match | the live map, fogged per team; kill feed; clock | your bot's status; a prompt sent now is for the next match | earlier rounds |
| Review | countdown to the next match | send the next prompt in the first 2 minutes | the round just played: every prompt, bot, stat, map |
| Finished | final standings | the record; no prompt box | every round |

## 3. From a prompt to a bot in the match

```mermaid
sequenceDiagram
    actor P as Participant
    participant S as Site (team page)
    participant W as Watcher (every minute)
    participant E as Team engineer<br/>(Claude Code, Sonnet)
    participant R as Runner
    participant G as 0 A.D. engine

    P->>S: Send prompt (team, name, text)
    S-->>P: accepted, for round N
    W->>S: new prompts?
    W->>E: build round N from this prompt,<br/>last bot and the last reveal
    E->>E: write strategy.py, run the offline tester
    E-->>W: done
    W->>W: sandbox check (bubblewrap)
    W->>S: upload the bot for round N
    S-->>P: team page: ready ✓ (or why it failed)
    Note over S,R: the last bot accepted before match N starts plays it
    R->>G: match N with every team's bot
    G-->>R: snapshots, kills, the end
    R->>S: results
    S-->>P: review: every prompt, bot and stat revealed
```

If the engineer fails twice, or a prompt misses the cutoff, the team's last good bot plays (or the
starter), and the team page says so.

## 4. A participant's round

```mermaid
flowchart LR
    A[Review starts] --> B[Scout: read the reveal<br/>/rounds/N]
    B --> C[Team talks in Slack<br/>notes in Linear]
    C --> D[Writer sends the prompt<br/>first 2 minutes]
    D --> E[Team page: engineer ready ✓]
    E --> F[Match: watch /live]
    F --> A
```

## Settings

| Setting | Where | Default |
|---|---|---|
| Teams (2–8), rounds, match and review minutes | Tournament tab → New tournament | 8 teams, 6 rounds, 5 + 5 min |
| Empty slots | Tournament tab | house bot |
| Team size | Tournament tab | 5 |
| Prompt cutoff | automatic: 2 min into the review, never later than the review minus the build time | 120 s |
| Server defaults | `~/.config/arena/env` (`ARENA_ROUNDS`, `ARENA_MATCH_MIN`, `ARENA_REVIEW_MIN`) | see `ops/env.example` |
