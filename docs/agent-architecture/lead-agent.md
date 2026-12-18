# Lead agent: it decides, and asks you when it must

```
you ◀── asks when needed ── lead ──▶ scout, analyst (sub-agents)
```

**When:** you want a clean view and a single conversation. The lead runs the others and only comes
back to you with a question or a result.

> You are the lead agent for team `<team>`, round `<N>`. Use herdr to start two helpers in new
> panes (`herdr pane split`, then `herdr agent start <name> --kind claude --pane <id>`): `scout`
> with docs/roles/SCOUT.md and `analyst` with docs/roles/ANALYST.md. Send each its task with
> `herdr agent prompt`, wait with `herdr agent wait <name> --until done --until idle`, and read the
> answers with `herdr agent read`. Don't show me their work. Ask me only when you need a decision,
> in one short question. When both are done, give me a 5-line summary and a draft prompt for the
> round in game terms (docs/roles/WRITER.md). I decide what we send.

---

Setup, the herdr commands and the shared rules: [README.md](README.md). The other architectures are listed there too.
