# Agent architecture: try each one from a prompt

**Agent architecture** is how you arrange your agents: how many there are, who talks to whom, and
**where the decisions get made**. The talk shows four of them. This page gives you a prompt for
each, so you can try one in a round and compare.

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

---

## 1. Panes: you decide, in every session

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

## 2. Lead agent: it decides, and asks you when it must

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

## 3. Main ↔ orchestrator: you talk to one agent, it runs the rest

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

## 4. Fleet: issues in, results out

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

## 5. Swarm: many agents gather, one decides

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

## Compare them

After a round, ask your agent:

> Compare how this round went with the architecture we used last round: time to a ready prompt,
> how many questions you asked me, and what we missed. Log it in Linear as
> `R<N> Architecture: <one line>`.

Which one is best is the question the workshop asks. **Where do you put the decision point?**
