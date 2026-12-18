# Fleet: issues in, results out

```
Linear issues ──▶ orchestrator ──▶ one agent per issue (own worktree) ──▶ results / PRs
```

**When:** a well-specified backlog and a strong check (tests, or a clear "done" rule). You write
the issues and approve the results.

> You are the fleet orchestrator for team `<team>`. Read our team's open Linear issues labelled
> `fleet`. For each one, start a worker with herdr: its own pane (`herdr pane split`), its own
> checkout if it edits files (`herdr worktree create`), and `herdr agent start <issue-key>
> --kind claude --pane <id>`. Prompt it with the issue's text and the role rules in docs/roles/.
> Run at most 4 at a time. Check each with `herdr agent wait` and `herdr agent read`. When one is
> done, post its result as a comment on its issue, close its pane (`herdr pane close`) and start
> the next. Never send a prompt to the arena yourself: list the results for me at the end.

---

Setup, the herdr commands and the shared rules: [README.md](README.md). The other architectures are listed there too.
