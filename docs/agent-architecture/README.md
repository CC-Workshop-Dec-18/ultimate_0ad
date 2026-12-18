# Agent architecture: try each one from a prompt

**Agent architecture** is how you arrange your agents: how many there are, who talks to whom, and
**where the decisions get made**. The talk shows four of them, plus the swarm. Each has its own page in this folder
with a prompt to paste, so you can try one in a round and compare.

Every architecture here runs in **[herdr](https://herdr.dev)**, a terminal workspace for coding
agents. Your main agent uses the `herdr` command to open panes, start more agents, send them work,
wait for them and read their answers.

## Before you start

1. Install herdr (`https://herdr.dev`), run `herdr`, and start Claude Code in its first pane:
   `claude`. Everything below assumes your agent runs **inside** herdr. It can check with
   `test "$HERDR_ENV" = 1`.
2. Open the repo (or the zip of it) in that pane, so the agent reads `CLAUDE.md` and the role rules
   in `docs/roles/`.
3. Paste one of the prompts below. Replace `<team>` with your team's slug (`rome`, `athens`, ...).

The herdr commands every prompt relies on (the agent can run `herdr pane` or `herdr agent` to see
the rest):

```bash
herdr pane split --current --direction right --cwd "$PWD"  # new pane; the JSON reply has its pane id
herdr agent start scout --kind claude --pane <pane-id>     # start Claude Code in it, named "scout"
herdr agent prompt scout "Read docs/roles/SCOUT.md. ..."   # give it work
herdr agent wait scout --until done --until idle --timeout 600000
herdr agent read scout                                     # read what it said
herdr agent list                                           # who is running, and their state
herdr worktree create ...                                  # its own git checkout, for agents that edit files
```

Rules for every architecture: the roles' rules still hold (public data only, be gentle with the
server, log in Linear, share in your team's Slack channel). **Nobody writes the bot**: your team's
prompt goes in the prompt box, and your team's agent turns it into `strategy.py`.

## The architectures

| # | Architecture | When |
|---|---|---|
| 1 | [Panes: you decide, in every session](panes.md) | 2 or 3 agents. Your attention is the limit. |
| 2 | [Lead agent: it decides, and asks you when it must](lead-agent.md) | you want a clean view and a single conversation. The lead runs the others and only comes back to you with a question or a result. |
| 3 | [Main ↔ orchestrator: you talk to one agent, it runs the rest](main-orchestrator.md) | several parallel tasks, and you want to stay out of the details. You talk only to **main**. Main hands the work to an **orchestrator** in its own pane, which runs the workers and reports back as a summary. |
| 4 | [Fleet: issues in, results out](fleet.md) | a well-specified backlog and a strong check (tests, or a clear "done" rule). You write the issues and approve the results. |
| 5 | [Swarm: many agents gather, one decides](swarm.md) | one big question that splits into many independent lookups (the Scout's job across 7 rival teams, for example). The agents gather; they don't act. |

## Compare them

After a round, ask your agent:

> Compare how this round went with the architecture we used last round: time to a ready prompt,
> how many questions you asked me, and what we missed. Log it in Linear as
> `R<N> Architecture: <one line>`.

Which one is best is the question the workshop asks. **Where do you put the decision point?**
