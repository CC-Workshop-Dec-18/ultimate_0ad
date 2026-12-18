# Onboarding: Agents on the Team

**Workshop:** Fri Dec 18, LIB 307, UAA. Bring a laptop and a charger.

Do these steps **before you arrive**. They take about 15 minutes. Start with the [README](README.md): it explains the game and links everything. If you get stuck, post in Slack `#help` (step 2), or come 10 minutes early and we'll help.

| Step | What | Done when |
|---|---|---|
| 1 | Clone the repo (optional) | `ultimate_0ad/` is on your laptop |
| 2 | Join the Slack | you can see `#all-cc-workshop-dec-18` |
| 3 | Join the Linear workspace | you can see the **CC Workshop Dec 18** workspace |
| 4 | Install Herdr | the Herdr app opens |
| 5 | Install Claude Code | `claude --version` prints a version and you're signed in |

---

## 1. Clone the repo (optional)

You don't need the repo to play: you send prompts from your team page. Clone it if you want your own Claude Code to read the rules and the reveals with you.

You need `git`:
- macOS: run `xcode-select --install`, or use `brew install git`.
- Windows: install [Git for Windows](https://git-scm.com/download/win). Claude Code needs it too.
- Linux: use your package manager.

```bash
git clone https://github.com/CC-Workshop-Dec-18/ultimate_0ad.git
cd ultimate_0ad
```

The repo is public, so you don't need a login to clone it.

You don't need a GitHub account to play. There are no keys or PINs: your team page is public (see "On the day").

## 2. Join the Slack

1. Open the invite link: <https://app.slack.com/t/ccworkshopdec18/join/cpSdPzrwqKv>.
2. Sign up with any email. Use a display name people will recognise.
3. Open `#all-cc-workshop-dec-18` and read the pinned welcome message.

On the day you'll join your team's channel (`#team-rome`, `#team-gaul`, …). Optionally, put the `#team-` channels in a sidebar section: Channels → ⋮ → Create section → "Teams", then drag them in.

## 3. Join the Linear workspace

1. Open the invite link: <https://linear.app/cc-workshop-dec-18/join/04876dd6d98d0126ca29d813f8ded8c2?s=5>.
2. Sign up with any email. Make sure you land in **CC Workshop Dec 18**: use the switcher at the top left if you have other Linear workspaces.
3. Open **Projects**. There's one project per team (Rome, Athens, Sparta, Gaul, Carthage, Persia, Maurya, Britain). Your team's project is your team's plan: one issue per idea, and one line after each round on what worked.

On the day you'll connect Linear to Claude Code (`/mcp`), so your agents can create and update issues. Read **How we use Linear** in the workspace first. The short version: at most 12 issues per team, and keep each issue's status current.

## 4. Install Herdr

Herdr lets you run and watch several Claude Code agents side by side.

- **Desktop app (recommended):** go to <https://herdr.dev/download/> and follow the steps for your system.
  - macOS: open the `.dmg` and drag Herdr into Applications.
  - macOS or Linux, from a terminal: `curl -fsSL https://releases.herdr.dev/app/install.sh | sh`.
- Check it: open the Herdr app. Then start a terminal pane in it and run `claude`.
- Prefer the terminal? The terminal version is at <https://herdr.dev/docs/install/>.

Windows support is newer. If Herdr won't run, you can still take part: pair with a teammate, or use several terminal windows.

## 5. Install Claude Code

- macOS or Linux: `curl -fsSL https://claude.ai/install.sh | bash`
- Windows (PowerShell): `irm https://claude.ai/install.ps1 | iex`
- Full guide: <https://docs.claude.com/en/docs/claude-code/setup>

Then:

```bash
claude --version
claude        # sign in when asked (Pro, Max, Team, Enterprise or Console account)
```

Inside the repo, run `claude` once and ask: *"Read AGENTS.md and tell me how a bot works."* If it answers, you're ready.

---

## On the day

1. **Pick a team:** go to **https://arena.gameplan-science.com/join**, enter your name, and pick a team with room, or "put me anywhere". You land on your team page `/team/<team>`, with:
   - your team's map view and bot status;
   - your Slack channel `#team-<team>`;
   - your Linear project.
2. **Work together:** everyone on a team shares the team page, the Slack channel and the Linear project. There are no keys or PINs.
3. **Ship a bot: send a prompt.** On your team page, write your strategy in plain words ("boom to 40 workers, then mass cavalry and raid their women; rebuild if we lose the army") and press **Send prompt**. Your team's engineer, a Claude Code session the organiser runs for your team, writes the bot from it, tests it and plays it in the next match. Your newest prompt wins; your page shows its status and, after the match, its code.
4. **Tournament:** three rounds; each is a 10-minute match (about an hour of game time), then a 5-minute review where **everything is revealed**: every team's prompt, code, stats and replay. Send your next prompt in the first two minutes of the review; its bot plays in the next match.

## Reference

- Arena API docs: <https://arena.gameplan-science.com/docs>
- How bots work: [AGENTS.md](AGENTS.md); starter bot: [factions/_template/strategy.py](factions/_template/strategy.py)
- Data and SQL for dashboards: [docs/DATA.md](docs/DATA.md)
- You don't need to install 0 A.D. Matches run on the organiser's machine. To watch replays or play locally, see 0 A.D. Release 28 at <https://play0ad.com/download/>.
