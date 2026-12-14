# handoff-band

See your context and rate limits at a glance, and hand off to a fresh session with one button.

A Claude Code mod (desktop app and terminal) that adds a band above the prompt.

- **Handoff bar** — shows how much of the context window the current conversation has filled ("Soon" at 50% or more, "Hand off" at 70% or more). When auto-compaction is set to run below the model's window (for example at 400k of a 1M window), the bar measures against that point instead, so the warnings come before the conversation is compacted.
- **Handoff & clear button** — asks Claude to write a handoff note, checks that the note is complete, runs `/clear`, and fills the new conversation's prompt with "Read the handoff note … and continue from there."
- **Limit bars** — 5-hour and weekly limit usage for Claude, GPT (Codex CLI) and Gemini (agy CLI), with the time left until each resets.

![The band in the Claude Code desktop app: a handoff bar at 34% with a Handoff & clear button, and 5-hour and weekly limit bars for Claude, GPT and Gemini](docs/band.png)

**Install** in the Claude Code prompt:
```
/plugin marketplace add taejunk79/handoff-band
/plugin install handoff-band@handoff-band
```
Restart Claude Code if the band does not appear. Needs Python 3.9 or later. More options under [Install](#install).

## Requirements

| Item | Details |
|---|---|
| Claude Code | A version that supports mods (hooks modules and the `AbovePrompt` band) |
| Python 3.9 or later | Uses the first of `python`, `python3` and `py` that runs. Standard library only |
| Codex CLI (optional) | Adds the GPT row |
| agy CLI (optional) | Adds the Gemini row |

Built and used on Windows 11. Paths in the code are written to work on macOS and Linux, but it has not been tested on those systems.

## Install

In the Claude Code prompt, run the two commands at the top of this page.

Or in one line from a shell:

```
claude plugin install handoff-band --marketplace taejunk79/handoff-band
```

When asked whether to add the marketplace, answer `y` and choose an install scope. In the desktop app, open + next to the prompt → Plugins → Add marketplace, enter `taejunk79/handoff-band`, then press Add plugin. If the band does not appear right away, restart Claude Code.

To remove it: `/plugin uninstall handoff-band@handoff-band`.

## What Handoff & clear does

1. Pressing the button sends Claude a request to write a handoff note. The note is added at the top of `worklog/session-handoff.md` in the working folder (earlier notes are kept).
2. When Claude ends the note with a completion marker (`<!-- handoff-done NUMBER -->`), the mod checks for that line in the file.
3. Once it is found, the mod runs `/clear` and fills the new conversation's prompt with a request to continue (you send it yourself).
4. If the marker is missing, the reply was stopped, or new work started in the meantime, the mod does not clear and shows a notice instead.

Handoff notes record the decisions and instructions from your conversation as they are. If you work in a public repository, decide whether to add `worklog/` to `.gitignore`.

## What the numbers mean

- **Handoff %** — the current conversation's context usage, as reported by the app. Measured against the auto-compaction point when that is below the model's window.
- **Limits on the Claude row** — your subscription limits, as reported by the app.
- **"Terminal today $… (N)" on the Claude row** — appears only if you used terminal Claude Code today (records whose `entrypoint` is `cli`). N is **processed tokens**: input, output, cache reads and cache writes added together. The amount is an **estimated API cost** from the price table in `scripts/cli_usage.py`, not your subscription bill. Models missing from the table are priced as opus.
- **GPT row** — the most recent limit values Codex CLI wrote to its session logs. They do not update while you are not using Codex. If you run Codex from more than one home (`~/.codex`, `~/.codex_*`, `$CODEX_HOME`), the latest value from any of them is shown and today's tokens are added up. If those homes are signed in to different accounts, the row shows the account used last.
- **"none" with a dashed bar** — the service has no such window (for example a plan with a weekly limit and no 5-hour limit): its latest reading gives the other window and leaves this one out. A plain "–" means the value could not be read.
- **Gemini row** — read by running `agy --print /usage` once every 30 minutes.
- A limit past its reset time is drawn as 0% instead of the old value. This is an estimate until a new value is read.
- Usage is read again every 5 minutes and when a reply finishes (at most once a minute).

## What it reads and writes

Reads only:

- `~/.claude/projects/**/*.jsonl` — terminal Claude Code logs (files changed in the last two days, all projects)
- `~/.codex/sessions/**/*.jsonl` — Codex session logs (tokens from the last two days, limits from the last 8 days). The same folder under `~/.codex_*` and `$CODEX_HOME` is read too; a session file copied into another home is counted once
- `~/.gemini/tmp/*/chats/*.json` — Gemini CLI logs

Writes:

- `worklog/session-handoff.md` in the working folder — written by Claude when you press the button.
- `handoff-band/gemini-usage.json` in the cache folder — limit values read through agy (`%LOCALAPPDATA%` on Windows, otherwise `$XDG_CACHE_HOME` or `~/.cache`).

It runs two external programs: Python (the script above) and agy (the `/usage` query, from an empty temporary folder). The mod itself sends nothing over the network. agy queries limits with its own account.

## Customizing

There is no settings screen. To change values, edit the files.

| What | Where |
|---|---|
| Handoff note path | `MEMO` in `hooks/register.tsx` |
| Sections of the handoff note | `handoffPrompt` in `hooks/register.tsx` |
| Handoff bar thresholds (50, 70%) | `CAUTION`, `URGENT` in `hooks/register.tsx` |
| Limit bar color thresholds (60, 85%) | `toneOf(used ?? 0, 60, 85)` in `hooks/register.tsx` |
| Price table for cost estimates | `PRICES` in `scripts/cli_usage.py` |
| agy query interval (30 minutes) | `GEMINI_EVERY` in `scripts/cli_usage.py` |

## Development

```
python tests/test_cli_usage.py     # tests usage totals with synthetic logs (no real logs, no agy)
claude plugin validate .
```

`tsconfig.json` points to the type settings that the app's mod development tools place in `.claude-plugin/types/`. That folder is not in the repository and is not needed to run the mod.

## Known limitations

- If the band is narrower than 52 cells in the desktop app (62 in the terminal), the button moves to the next row.
- If the Codex or Gemini log format or the `agy /usage` output changes, that row may disappear (the rest of the band still shows).
- Log folders in non-default locations (other than `~/.claude`, `~/.codex`, `~/.codex_*`, `$CODEX_HOME`, `~/.gemini`) are not supported.
- The Claude row shows only the windows the app reports to plugins (5-hour, weekly, a gateway's spend limit). A separate per-model weekly limit is not reported, so it is not shown.

## License

MIT — see `LICENSE`.
