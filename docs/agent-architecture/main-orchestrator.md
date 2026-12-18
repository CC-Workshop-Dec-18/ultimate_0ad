# Main ↔ orchestrator: you talk to one agent, it runs the rest

```
you ◀──▶ main ◀── summary ── orchestrator ──▶ scout, analyst, writer, ...
```

**When:** several parallel tasks, and you want to stay out of the details. You talk only to
**main**. Main hands the work to an **orchestrator** in its own pane, which runs the workers and
reports back as a summary.

> You are my main agent for team `<team>`. Don't do the work yourself. Use herdr to start an
> orchestrator in a new pane (`herdr pane split --current --direction right`, then
> `herdr agent start orchestrator --kind claude --pane <id>`), and prompt it with this:
> "You are the orchestrator for team `<team>`, round `<N>`. Start one worker per role in new herdr
> panes (`scout`, `analyst`, `writer`; their rules are in docs/roles/), give each its task with
> `herdr agent prompt`, wait for them with `herdr agent wait`, and read their results with
> `herdr agent read`. Write a summary of at most 8 lines to `notes/round-<N>.md`, then say DONE."
> Wait for it (`herdr agent wait orchestrator --until done --until idle --timeout 900000`), read the
> summary, and tell me only the decisions I need to make. Send the orchestrator my answers with
> `herdr agent prompt orchestrator "..."`.

---

Setup, the herdr commands and the shared rules: [README.md](README.md). The other architectures are listed there too.
