# Panes: you decide, in every session

```
you ──▶ agent   agent   agent        (you switch between them)
```

**When:** 2 or 3 agents. Your attention is the limit.

You open the panes yourself and talk to each agent directly. One agent sets up the layout and then
gets out of the way:

> Use herdr to set up my workspace for round `<N>` on team `<team>`. Split this pane twice
> (`herdr pane split --current --direction right`, then `--direction down`) and start Claude Code in
> each new pane with `herdr agent start`, named `scout` and `analyst`. Prompt each with its role:
> `scout` reads docs/roles/SCOUT.md, `analyst` reads docs/roles/ANALYST.md; both work on team
> `<team>`, round `<N>`. Then stop: I'll talk to each of them myself. You are the Writer
> (docs/roles/WRITER.md).

---

Setup, the herdr commands and the shared rules: [README.md](README.md). The other architectures are listed there too.
