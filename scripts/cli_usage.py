"""Tokens used today (local date) and 5-hour and weekly limits for terminal Claude Code, Codex CLI and agy (Gemini). Prints one line of JSON.

Read-only: ~/.claude/projects/**/*.jsonl, ~/.codex/sessions/**/*.jsonl (also under ~/.codex_* and $CODEX_HOME), ~/.gemini/tmp/*/chats/*.json,
plus `agy --print /usage` once every 30 minutes if agy is installed. A broken log line is skipped on its own.
"""
import datetime as dt
import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HOME = os.path.expanduser("~")
TODAY = dt.date.today()
NOW = time.time()
SINCE = NOW - 2 * 86400  # today's tokens: read only files changed in the last two days
LIMIT_SINCE = NOW - 8 * 86400  # limits: go back as far as a weekly (7-day) window can still be live

# API prices for the cost estimate (USD per million tokens: input, output). Not subscription billing. Unknown models use opus prices.
PRICES = [("fable", 10.0, 50.0), ("mythos", 10.0, 50.0), ("opus", 5.0, 25.0),
          ("sonnet", 3.0, 15.0), ("haiku", 1.0, 5.0)]


def num(x):
    """Accept only finite numbers of 0 or more (booleans, strings and NaN become 0)."""
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x >= 0 else 0


def obj(x):
    return x if isinstance(x, dict) else {}


def price(model):
    m = (model or "").lower() if isinstance(model, str) else ""
    for k, i, o in PRICES:
        if k in m:
            return i, o
    return 5.0, 25.0


def is_today(ts):
    if ts is None:
        return False
    try:
        if isinstance(ts, (int, float)):
            if ts > 1e12:
                ts /= 1000
            d = dt.datetime.fromtimestamp(ts)
        else:
            d = dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone()
        return d.date() == TODAY
    except Exception:
        return False


def recent(paths, since):
    out = []
    for p in paths:
        try:
            t = os.path.getmtime(p)
        except OSError:
            continue
        if t >= since:
            out.append((t, p))
    out.sort(reverse=True)  # newest first
    return out


def lines(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            yield from fh
    except OSError:
        return  # if one file cannot be opened, still read the rest


def claude_cli():
    tokens, cost, seen, found = 0, 0.0, set(), False
    files = glob.glob(os.path.join(HOME, ".claude", "projects", "**", "*.jsonl"), recursive=True)
    for _t, f in recent(files, SINCE):
        for line in lines(f):
            if '"usage"' not in line or '"cli"' not in line:  # quick filter; the real check uses entrypoint after parsing
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict) or d.get("entrypoint") != "cli" or d.get("type") != "assistant":
                continue
            m = obj(d.get("message"))
            u = m.get("usage")
            if not isinstance(u, dict) or not is_today(d.get("timestamp")):
                continue
            key = (str(m.get("id")), str(d.get("requestId")))
            if key in seen:
                continue
            seen.add(key)
            found = True
            i, o = price(m.get("model"))
            cr = num(u.get("cache_read_input_tokens"))
            cw = num(u.get("cache_creation_input_tokens"))
            w1 = min(cw, num(obj(u.get("cache_creation")).get("ephemeral_1h_input_tokens")))
            w5 = cw - w1
            inp = num(u.get("input_tokens"))
            out = num(u.get("output_tokens"))
            tokens += inp + out + cr + cw
            cost += (inp * i + out * o + cr * i * 0.1 + w5 * i * 1.25 + w1 * i * 2.0) / 1e6
    return {"tokens": int(tokens), "cost": round(cost, 2)} if found else None


def to_epoch(ts):
    try:
        if isinstance(ts, (int, float)) and not isinstance(ts, bool):
            return ts / 1000 if ts > 1e12 else float(ts)
        return dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


SLOT_KINDS = ("five_hour", "seven_day")


def no_limit(kind):
    """A window the service is known not to have (for example a plan with a weekly limit only). The band draws it as 'none'."""
    return {"kind": kind, "none": True, "percentUsed": 0, "resetsAt": None}


def used_percent(w):
    """used_percent of one Codex window as a finite number, or None if the window is missing or broken."""
    if not isinstance(w, dict):
        return None
    try:
        used = float(w.get("used_percent"))
    except (TypeError, ValueError):
        return None
    return used if math.isfinite(used) else None


def codex_limits(rate_limits, event_ts):
    """Convert rate_limits from a Codex token_count event to the band's format.
    A window past its reset time keeps that time (the band draws it as 0%); if no window is still live, nothing is returned.
    A window the event leaves out (null or no key) while every other one reads cleanly is returned as no_limit()."""
    out = []
    if not isinstance(rate_limits, dict):
        return out
    live = unknown = False
    for slot, default_kind in (("primary", "five_hour"), ("secondary", "seven_day")):
        w = rate_limits.get(slot)
        if w is None:
            continue  # the service reports no such window
        used = used_percent(w)
        if used is None:
            unknown = True  # present but unreadable: not the same as absent
            continue
        minutes = w.get("window_minutes")
        kind = default_kind
        if isinstance(minutes, (int, float)) and not isinstance(minutes, bool):
            kind = "five_hour" if minutes <= 12 * 60 else "seven_day"
        reset = None
        if w.get("resets_at") is not None:
            reset = to_epoch(w.get("resets_at"))
        elif w.get("resets_in_seconds") is not None and event_ts is not None:
            try:
                reset = event_ts + float(w.get("resets_in_seconds"))
            except (TypeError, ValueError):
                reset = None
        if reset is None and kind == "seven_day" and event_ts is not None and event_ts < SINCE:
            unknown = True
            continue  # do not use old values with an unknown reset time
        if reset is None or reset > time.time():
            live = True
        iso = dt.datetime.fromtimestamp(reset, dt.timezone.utc).isoformat() if reset else None
        out.append({"kind": kind, "percentUsed": round(max(0.0, min(100.0, used)), 1), "resetsAt": iso})
    if not live:
        return []  # every window has reset since this event: nothing current to show
    if not unknown:
        have = {l["kind"] for l in out}
        out += [no_limit(k) for k in SLOT_KINDS if k not in have]
    return out


def usable(rl):
    """Is this a general limit to show (limit_id codex or missing) with a readable value for at least one of 5-hour and weekly?
    Keeps an empty or broken event (for example limit_id premium with null primary and secondary) from wiping the bars when it arrives last."""
    if not isinstance(rl, dict) or rl.get("limit_id") not in (None, "codex"):
        return False
    return any(used_percent(rl.get(s)) is not None for s in ("primary", "secondary"))


def codex_homes():
    """Every Codex home of this user: ~/.codex, $CODEX_HOME if set, and sibling folders named ~/.codex_*.
    One account can write its session logs under several homes (for example a second home with a lighter config)."""
    cands = [os.path.join(HOME, ".codex")]
    env = os.environ.get("CODEX_HOME")
    if env:
        cands.append(os.path.expanduser(env))
    cands += sorted(glob.glob(os.path.join(HOME, ".codex_*")))
    seen, out = set(), []
    for c in cands:
        try:
            key = os.path.normcase(os.path.realpath(c))
            if key in seen or not os.path.isdir(c):
                continue
        except OSError:
            continue
        seen.add(key)
        out.append(c)
    return out


def codex_rollouts(homes):
    """Session logs of every home, each session once: a copy in a backup home or a shared sessions folder is skipped
    (same real path, or same file name: the name carries the session id). The first home listed wins."""
    seen, out = set(), []
    for base in homes:
        for f in sorted(glob.glob(os.path.join(base, "sessions", "**", "*.jsonl"), recursive=True)):
            keys = {os.path.basename(f).lower()}
            try:
                keys.add(os.path.normcase(os.path.realpath(f)))
            except OSError:
                pass
            if keys & seen:
                continue
            seen |= keys
            out.append(f)
    return out


def codex():
    homes = codex_homes()
    if not homes:
        return None
    tokens = 0
    latest_ts, latest_limits = -1.0, None
    for mtime, f in recent(codex_rollouts(homes), LIMIT_SINCE):
        if mtime < SINCE and latest_limits is not None and mtime < latest_ts:
            break  # too old for today's tokens, and no event in it can be later than the limits already found
        prev_total = None
        for line in lines(f):
            if "token_count" not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            p = obj(d.get("payload"))
            if p.get("type") != "token_count":
                continue
            info = obj(p.get("info"))
            ets = to_epoch(d.get("timestamp"))
            rl = p.get("rate_limits") or info.get("rate_limits")
            if usable(rl) and ets is not None and ets > latest_ts:
                latest_ts, latest_limits = ets, rl
            # amount added by this event = increase in the session total (0 if the same total repeats). Without a total, use last
            total = obj(info.get("total_token_usage")).get("total_tokens")
            last = num(obj(info.get("last_token_usage")).get("total_tokens"))
            if isinstance(total, (int, float)) and not isinstance(total, bool) and math.isfinite(total):
                inc = last if prev_total is None or total < prev_total else total - prev_total
                prev_total = total
            else:
                inc = last
            if is_today(d.get("timestamp")):
                tokens += num(inc)
    limits = codex_limits(latest_limits, latest_ts if latest_ts > 0 else None)
    return {"tokens": int(tokens), "cost": None, "limits": limits}


GEMINI_EVERY = 30 * 60  # seconds between agy calls. A call takes about 6 seconds and limits move slowly, so call it less often than the band's 5-minute cycle
GEMINI_KINDS = {"five hour": "five_hour", "weekly": "seven_day"}


def cache_dir():
    """Per-user cache folder (never the shared temp folder)."""
    root = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME") or os.path.join(HOME, ".cache")
    d = os.path.join(root, "handoff-band")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def parse_gemini_usage(text):
    """From agy '/usage' output (tab-separated lines: group, '… Limit Remaining', % left, reset time), return the Gemini group as [kind, % used, reset ISO]."""
    rows, listed = [], set()
    for line in text.splitlines():
        parts = [x.strip() for x in line.split("\t")]
        if len(parts) < 3 or parts[0].lower() != "gemini models":
            continue
        m = re.match(r"(five hour|weekly) limit remaining$", parts[1].lower())
        if not m:
            continue
        listed.add(GEMINI_KINDS[m.group(1)])
        try:
            remaining = float(parts[2].rstrip("%"))
        except ValueError:
            continue
        if not math.isfinite(remaining):
            continue
        rows.append([GEMINI_KINDS[m.group(1)], round(max(0.0, min(100.0, 100.0 - remaining)), 1), parts[3] if len(parts) > 3 else None])
    if rows:  # a window with no line at all, next to one that read cleanly, is a window the plan does not have
        rows += [[k, "none", None] for k in SLOT_KINDS if k not in listed]
    return rows


def read_agy_usage():
    exe = shutil.which("agy") or os.path.join(HOME, "AppData", "Local", "agy", "bin", "agy.exe")
    if not os.path.exists(exe):
        return []
    work = None
    try:
        work = tempfile.mkdtemp(prefix="agy-", dir=cache_dir())  # run from an empty folder of its own
        r = subprocess.run([exe, "--print", "/usage", "--output-format", "text", "--print-timeout", "40s"],
                           cwd=work, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, timeout=45,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return parse_gemini_usage(r.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return []
    finally:
        if work:
            shutil.rmtree(work, ignore_errors=True)


def gemini_limits():
    """Gemini 5-hour and weekly limits. Within GEMINI_EVERY, use the cached value; after that, call agy once. If unreadable, return an empty list (no row is shown)."""
    try:
        cache = os.path.join(cache_dir(), "gemini-usage.json")
    except OSError:
        cache = None
    rows = None
    if cache:
        try:
            with open(cache, encoding="utf-8") as fh:
                c = json.load(fh)
            if 0 <= NOW - float(c["at"]) < GEMINI_EVERY and isinstance(c["rows"], list):
                rows = c["rows"]
        except (OSError, ValueError, KeyError, TypeError):
            rows = None
    if rows is None:
        rows = read_agy_usage()
        if cache:  # record the time even on failure, so repeated failures do not start agy every 5 minutes
            try:
                fd, tmp = tempfile.mkstemp(dir=os.path.dirname(cache), suffix=".tmp")
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump({"at": NOW, "rows": rows}, fh)
                os.replace(tmp, cache)  # swap in atomically (so a parallel run never reads a half-written file)
            except OSError:
                pass
    out = []
    for row in rows:
        try:
            if row[1] == "none" and row[0] in SLOT_KINDS:
                out.append(no_limit(row[0]))
                continue
            kind, used, iso = row[0], float(row[1]), row[2]
        except (IndexError, KeyError, TypeError, ValueError):
            continue
        if kind not in ("five_hour", "seven_day") or not math.isfinite(used):
            continue
        reset = to_epoch(iso) if iso else None
        if reset is not None and reset < 86400:  # 1970-01-01 means the window has not started yet
            iso = None
        out.append({"kind": kind, "percentUsed": used, "resetsAt": iso if isinstance(iso, str) else None})
    return out


def gemini():
    base = os.path.join(HOME, ".gemini")
    tokens = None
    if os.path.isdir(base):
        tokens = 0
        for _t, f in recent(glob.glob(os.path.join(base, "tmp", "*", "chats", "*.json")), SINCE):
            try:
                with open(f, encoding="utf-8", errors="replace") as fh:
                    d = json.load(fh)
            except (OSError, ValueError):
                continue
            for msg in d.get("messages", []) if isinstance(d, dict) and isinstance(d.get("messages"), list) else []:
                if isinstance(msg, dict) and is_today(msg.get("timestamp")):
                    tokens += num(obj(msg.get("tokens")).get("total"))
    limits = gemini_limits()  # read agy limits even without ~/.gemini
    if tokens is None and not limits:
        return None
    return {"tokens": int(tokens or 0), "cost": None, "limits": limits}


def safe(fn):
    try:
        return fn()
    except Exception:
        return None


print(json.dumps({"claude": safe(claude_cli), "codex": safe(codex), "gemini": safe(gemini)}))
sys.stdout.flush()
