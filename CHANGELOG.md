# Changelog

## 0.3.2 — 2026-12-14

- **GPT row**: Codex session logs are now read from every home (`~/.codex`, `~/.codex_*`, `$CODEX_HOME`), not `~/.codex` only. Before, limits used from a second home did not show. A session file copied into another home is counted once.
- **No 5-hour limit**: a window the service does not have (a plan with a weekly limit only) is drawn as a dashed bar and "none" on the Claude, GPT and Gemini rows. A value that could not be read still shows "–".
- A Codex event with an unreadable percentage no longer replaces an earlier good one, and an old log copied today no longer hides later limits in an older file.
- A Codex window past its reset time is passed on with that time (the band draws it as 0%) while another window is still live.

## 0.3.1 — 2026-12-11

- The Handoff bar now measures against the auto-compaction point when that is below the model's window (for example 400k of a 1M window). Before, it measured against the model's window only, so the conversation could be compacted while the bar still said "OK".

## 0.3.0 — 2026-12-11 (first public release)

Addresses the findings of a code review before release. All documentation and on-screen text are now in English, and the handoff note moved to `worklog/session-handoff.md`.

**Handoff & clear**
- If the handoff request cannot be sent, the band returns to idle instead of staying stuck in "writing".
- Pressing the button repeatedly starts the handoff only once.
- The state is checked again just before clearing. If new work started in the meantime, the conversation is not cleared.
- The completion marker is matched as the whole comment line (`<!-- handoff-done NUMBER -->`).
- The resume flag is cleared only after the new conversation's prompt is filled (if filling fails, it is filled again on the next start).
- A new conversation always starts idle.

**Usage and limits**
- If `python` is missing, `python3` and then `py` are tried.
- A log line with a broken structure is skipped on its own (before, it wiped out that service's values entirely).
- Terminal Claude records are selected by their `entrypoint` value after parsing the JSON.
- Codex tokens are counted as increases in the session total (a repeated total counts as 0). The database fallback, which could not tell whether values were from today, was removed.
- Codex limits are looked up in records from the last 8 days (before, 2 days, so a still-valid weekly limit disappeared after a few days off).
- Gemini limits are read through agy even when there is no `~/.gemini` folder.
- The Gemini limit cache now lives in the per-user cache folder, not the shared temp folder, and is replaced atomically. agy runs from a fresh empty folder on every call.
- "Terminal today" shows only when the value was read today.

**Repository**
- Added README, LICENSE (MIT), `.gitignore` and synthetic log tests (`tests/test_cli_usage.py`).

## 0.2.2 — 2026-11-30
- Keeps the button on the first row from being cut off in a narrow window: the bar shrinks to fit, and in a narrow band the button moves to the next row.

## 0.2.1 — 2026-11-30
- Removed today's token counts from the service rows, leaving only the 5-hour and weekly limit bars. The 5-hour and Weekly cells now line up on every row.
