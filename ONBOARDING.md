# Onboarding: Agents on the Team

**Workshop:** Fri Dec 18, LIB 307, UAA. Bring a laptop and a charger.

Do these 5 steps **before you arrive**. They take about 15 minutes. If you get stuck, post in Slack `#help` (step 2), or come 10 minutes early and we'll help.

| Step | What | Done when |
|---|---|---|
| 1 | Clone the repo | `ultimate_0ad/` is on your laptop |
| 2 | Join the Slack | you can see `#all-cc-workshop-dec-18` |
| 3 | Join the Linear workspace | you can see the **CC Workshop Dec 18** workspace |
| 4 | Install Herdr | the Herdr app opens |
| 5 | Install Claude Code | `claude --version` prints a version and you're signed in |

---

## 1. Clone the repo

You need `git`:
- macOS: run `xcode-select --install`, or use `brew install git`.
- Windows: install [Git for Windows](https://git-scm.com/download/win). Claude Code needs it too.
- Linux: use your package manager.

```bash
git clone https://github.com/CC-Workshop-Dec-18/ultimate_0ad.git
cd ultimate_0ad
```

The repo is public, so you don't need a login to clone it.

You don't need a GitHub account to play. You can upload bots with your team key (see "On the day").

## 2. Join the Slack

1. Open the invite link: <https://app.slack.com/t/ccworkshopdec18/join/cpSdPzrwqKv>.
2. Sign up with any email. Use a display name people will recognise.
3. Open `#all-cc-workshop-dec-18` and read the pinned welcome message.

On the day you'll join your team's channel (`#team-rome`, `#team-gaul`, …). Optionally, put the `#team-` channels in a sidebar section: Channels → ⋮ → Create section → "Teams", then drag them in.

## 3. Join the Linear workspace

1. Open the invite link: <https://linear.app/cc-workshop-dec-18/join/04876dd6d98d0126ca29d813f8ded8c2?s=5>.
2. Sign up with any email. Make sure you land in **CC Workshop Dec 18**: use the switcher at the top left if you have other Linear workspaces.
3. Open **Projects**. There's one project per team (Rome, Athens, Sparta, Gaul, Carthage, Persia, Maurya, Britain). Your team's project is where your agents file work.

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

1. **Pick a team:** go to **https://arena.gameplan-science.com/join**, enter your name, and pick a team with room, or "put me anywhere". You'll see:
   - your team key `ccworkshop_<team>_<PIN>` (the 4-digit PIN keeps outsiders out; share the key only with your team);
   - your team page;
   - your Slack channel `#team-<team>`;
   - your Linear project.
2. **Work together:** everyone on a team shares the key, the Slack channel and the Linear project.
3. **Ship a bot:** start from `factions/_template/general.py` and upload it:

   ```bash
   curl -H "X-Team-Key: $TEAM_KEY" -F bot=@general.py https://arena.gameplan-science.com/api/submit
   ```

   Your team page has an upload box too.
4. **Tournament:** each round is a 5-minute match, then a 5-minute review where **everything is revealed**: every team's code, stats and replay. Upload your next bot during the review; it plays in the next match.

## Reference

- Arena API docs: <https://arena.gameplan-science.com/docs>
- How bots work: [AGENTS.md](AGENTS.md); starter bot: [factions/_template/general.py](factions/_template/general.py)
- Data and SQL for dashboards: [docs/DATA.md](docs/DATA.md)
- You don't need to install 0 A.D. Matches run on the organiser's machine. To watch replays or play locally, see 0 A.D. Release 28 at <https://play0ad.com/download/>.
