# Swarm: many agents gather, one decides

```
question ──▶ 5 searchers in parallel ──▶ one synthesis ──▶ you
```

**When:** one big question that splits into many independent lookups (the Scout's job across 7
rival teams, for example). The agents gather; they don't act.

> Use herdr to run a swarm for team `<team>`, round `<N>`. Start 7 agents in new panes, one per
> rival team (`herdr agent start scout-<rival> --kind claude --pane <id>`). Prompt each: "Read
> docs/roles/SCOUT.md. Report on `<rival>` only: its prompts and code for every revealed round, its
> fights in the replays, its diplomacy. Answer in 5 lines with sources." Wait for all of them
> (`herdr agent wait`), read each answer (`herdr agent read`), close their panes, and give me one
> rivals report: one line per team, the biggest threat and the best possible ally.

---

Setup, the herdr commands and the shared rules: [README.md](README.md). The other architectures are listed there too.
