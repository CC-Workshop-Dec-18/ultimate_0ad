# Working as a team: Slack and Linear

- **Slack (`#team-<nation>`) is the conversation.** Debate, paste links from the reveal ("Persia rushed at
  6:00"), draft the prompt together, and agree who sends it.
- **Linear (your team's project) is the plan.** One issue per idea ("Raid their workers at 7:00", "Never stop
  training soldiers"). After each round, write one line on what worked and what didn't: it's your team's
  memory between rounds. Keep to 12 issues or fewer, with their status up to date.
- **Rotate three roles each round:** the **scout** reads the other teams' prompts, the **analyst** reads your
  stats and rejected orders, the **writer** owns the prompt and sends it.
- Want your own Claude Code to help? Connect Linear to it with `/mcp`, open it in a clone of this repo, and ask
  *"Read AGENTS.md and the last round's reveal, then help us write a better prompt."*

## Your team's links

| Team page | Slack channel |
|---|---|
| [Rome](https://arena.gameplan-science.com/team/rome) | `#team-rome` |
| [Athens](https://arena.gameplan-science.com/team/athens) | `#team-athens` |
| [Sparta](https://arena.gameplan-science.com/team/sparta) | `#team-sparta` |
| [Gaul](https://arena.gameplan-science.com/team/gaul) | `#team-gaul` |
| [Carthage](https://arena.gameplan-science.com/team/carthage) | `#team-carthage` |
| [Persia](https://arena.gameplan-science.com/team/persia) | `#team-persia` |
| [Maurya](https://arena.gameplan-science.com/team/maurya) | `#team-maurya` |
| [Britain](https://arena.gameplan-science.com/team/britain) | `#team-britain` |

Each team also has a Linear project with the same name.

[← Back to the README](../README.md)

## Roles and your agents

Each round, rotate **Scout**, **Analyst** and **Writer**. The rules for each role's agent, and what
it logs in Linear and shares in Slack, are in [docs/roles/](roles/README.md).

To try different **agent architectures** (panes, a lead agent, main ↔ orchestrator, a fleet, a
swarm), paste a prompt from [docs/agent-architecture/](agent-architecture/README.md), one page per architecture. Each one runs in herdr.
