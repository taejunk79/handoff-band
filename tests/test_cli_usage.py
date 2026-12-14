"""Regression tests for cli_usage.py: runs the script against synthetic logs in a fake home folder (no real logs, no agy).

    python tests/test_cli_usage.py
"""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import time

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "cli_usage.py")
NOW = time.time()
ISO_NOW = dt.datetime.now(dt.timezone.utc).isoformat()
IN_2H = dt.datetime.fromtimestamp(NOW + 7200, dt.timezone.utc).isoformat()
IN_4D = dt.datetime.fromtimestamp(NOW + 4 * 86400, dt.timezone.utc).isoformat()
AGO_3D = dt.datetime.fromtimestamp(NOW - 3 * 86400, dt.timezone.utc).isoformat()


def write(path, text, mtime=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    if mtime is not None:
        os.utime(path, (mtime, mtime))


AGO_1H = dt.datetime.fromtimestamp(NOW - 3600, dt.timezone.utc).isoformat()
AGO_2H = dt.datetime.fromtimestamp(NOW - 7200, dt.timezone.utc).isoformat()
AGO_6D = dt.datetime.fromtimestamp(NOW - 6 * 86400, dt.timezone.utc).isoformat()
T_EARLY = dt.datetime.fromtimestamp(NOW - 20, dt.timezone.utc).isoformat()  # two events a few seconds apart, both today
T_LATE = dt.datetime.fromtimestamp(NOW - 10, dt.timezone.utc).isoformat()
GEMINI_ROWS = [["five_hour", 12.0, IN_2H], ["seven_day", 40.0, IN_4D], {}, ["x"]]


def run(home, codex_home=None, gemini_rows=GEMINI_ROWS):
    env = dict(os.environ, HOME=home, USERPROFILE=home, LOCALAPPDATA=os.path.join(home, "cache"),
               XDG_CACHE_HOME=os.path.join(home, "cache"), PATH="")
    env.pop("CODEX_HOME", None)  # never inherit the real one
    if codex_home is not None:
        env["CODEX_HOME"] = codex_home
    # pre-seed the cache as if just read, so agy is not called
    write(os.path.join(home, "cache", "handoff-band", "gemini-usage.json"),
          json.dumps({"at": NOW, "rows": gemini_rows}))
    r = subprocess.run([sys.executable, "-I", SCRIPT], env=env, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def claude_line(entry, mid, rid, usage, spaced=False):
    d = {"type": "assistant", "entrypoint": entry, "timestamp": ISO_NOW, "requestId": rid,
         "message": {"id": mid, "model": "claude-opus-x", "usage": usage}}
    return json.dumps(d) if spaced else json.dumps(d, separators=(",", ":"))


def codex_line(total, last, limits=None, ts=ISO_NOW):
    p = {"type": "token_count", "info": {"total_token_usage": {"total_tokens": total},
                                         "last_token_usage": {"total_tokens": last}}}
    if limits is not None:
        p["rate_limits"] = limits
    return json.dumps({"timestamp": ts, "payload": p})


def kinds_of(x):
    """kind -> percent used, leaving out windows marked none."""
    return {l["kind"]: l["percentUsed"] for l in (x or {}).get("limits", []) if not l.get("none")}


def nones(x):
    return [l["kind"] for l in (x or {}).get("limits", []) if l.get("none")]


def main():
    fails = []

    def check(name, cond):
        print(("ok   " if cond else "FAIL ") + name)
        if not cond:
            fails.append(name)

    with tempfile.TemporaryDirectory() as home:
        cl = os.path.join(home, ".claude", "projects", "p", "a.jsonl")
        write(cl, "\n".join([
            claude_line("cli", "m1", "r1", {"input_tokens": 10, "output_tokens": 5}),
            claude_line("cli", "m2", "r2", {"input_tokens": 100, "output_tokens": 0}, spaced=True),  # JSON with spaces
            claude_line("cli", "m1", "r1", {"input_tokens": 10, "output_tokens": 5}),  # duplicate of the same response
            claude_line("claude-desktop", "m3", "r3", {"input_tokens": 999, "output_tokens": 0}),  # app records are not counted
            '{"type":"assistant","entrypoint":"cli","usage":1,"message":[1,2]}',  # broken structure
            '{"type":"assistant","entrypoint":"cli","timestamp":"%s","requestId":"r4","message":{"id":"m4","usage":{"input_tokens":"x","output_tokens":7}}}' % ISO_NOW,
            "not json",
        ]) + "\n")
        cx = os.path.join(home, ".codex", "sessions", "2026", "s.jsonl")
        lim = {"limit_id": "codex", "primary": {"used_percent": 30, "window_minutes": 300, "resets_at": IN_2H},
               "secondary": {"used_percent": 55, "window_minutes": 10080, "resets_at": IN_4D}}
        write(cx, "\n".join([
            codex_line(100, 100, lim),
            codex_line(100, 100),  # repeat with the same total -> 0
            codex_line(250, 150),
            codex_line(250, 150, {"limit_id": "premium", "primary": None, "secondary": None}),  # empty limits are ignored
            '{"timestamp":"%s","payload":{"type":"token_count","info":[]}}' % ISO_NOW,  # broken structure
        ]) + "\n")
        old = os.path.join(home, ".codex", "sessions", "2026", "old.jsonl")  # weekly limit in a three-day-old file (still valid)
        write(old, codex_line(5, 5, {"limit_id": "codex", "secondary": {"used_percent": 77, "window_minutes": 10080, "resets_at": IN_4D}}, ts=AGO_3D) + "\n",
              mtime=NOW - 3 * 86400)
        out = run(home)

        c = out["claude"]
        check("claude: spaced JSON counted; duplicates, app records and broken lines skipped -> 10+5+100+7 = 122", c is not None and c["tokens"] == 122)
        x = out["codex"]
        check("codex: sum of total increases -> 250", x is not None and x["tokens"] == 250)
        kinds = {l["kind"]: l["percentUsed"] for l in x["limits"]}
        check("codex: latest limits 5h 30, weekly 55", kinds == {"five_hour": 30.0, "seven_day": 55.0})
        g = out["gemini"]
        check("gemini: agy limits appear even without ~/.gemini", g is not None and len(g["limits"]) == 2)
        check("gemini: broken cache rows are skipped", g is not None and {l["kind"] for l in g["limits"]} == {"five_hour", "seven_day"})

    with tempfile.TemporaryDirectory() as home:
        old = os.path.join(home, ".codex", "sessions", "old.jsonl")
        write(old, codex_line(5, 5, {"limit_id": "codex", "secondary": {"used_percent": 77, "window_minutes": 10080, "resets_at": IN_4D}}, ts=AGO_3D) + "\n",
              mtime=NOW - 3 * 86400)
        out = run(home)
        x = out["codex"]
        check("codex: reads a still-valid weekly limit from a file older than two days",
              x is not None and [(l["kind"], l["percentUsed"]) for l in x["limits"] if not l.get("none")] == [("seven_day", 77.0)])
        check("codex: an event with no 5-hour window at all marks 5-hour as none", x is not None and nones(x) == ["five_hour"])
        check("codex: tokens not from today are 0", x is not None and x["tokens"] == 0)
        check("claude: null when there are no records", out["claude"] is None)

    lim_early = {"limit_id": "codex", "primary": {"used_percent": 12, "window_minutes": 300, "resets_at": IN_2H},
                 "secondary": {"used_percent": 33, "window_minutes": 10080, "resets_at": IN_4D}}
    lim_late = {"limit_id": "codex", "primary": {"used_percent": 100, "window_minutes": 300, "resets_at": IN_2H},
                "secondary": {"used_percent": 47, "window_minutes": 10080, "resets_at": IN_4D}}

    # two homes of one account: the later limits win, today's tokens add up, a copied session is counted once
    with tempfile.TemporaryDirectory() as home:
        write(os.path.join(home, ".codex", "sessions", "2026", "rollout-a.jsonl"), codex_line(100, 100, lim_early, ts=T_EARLY) + "\n")
        write(os.path.join(home, ".codex_ext", "sessions", "2026", "rollout-b.jsonl"), codex_line(40, 40, lim_late, ts=T_LATE) + "\n")
        write(os.path.join(home, ".codex_backup", "sessions", "old", "rollout-a.jsonl"), codex_line(100, 100, lim_early, ts=T_EARLY) + "\n")
        third = os.path.join(home, "elsewhere")
        write(os.path.join(third, "sessions", "rollout-c.jsonl"), codex_line(7, 7) + "\n")
        x = run(home, codex_home=third)["codex"]
        check("codex: limits come from the home with the later event -> 5h 100, weekly 47", x is not None and kinds_of(x) == {"five_hour": 100.0, "seven_day": 47.0})
        check("codex: tokens add up over homes and $CODEX_HOME, a copied session once -> 100+40+7 = 147", x is not None and x["tokens"] == 147)
        x = run(home, codex_home=os.path.join(home, "missing"))["codex"]
        check("codex: a $CODEX_HOME that does not exist is ignored -> 140", x is not None and x["tokens"] == 140)

    with tempfile.TemporaryDirectory() as home:
        write(os.path.join(home, ".codex_ext", "sessions", "rollout-b.jsonl"), codex_line(40, 40, lim_late) + "\n")
        x = run(home)["codex"]
        check("codex: works with a second home only (no ~/.codex)", x is not None and x["tokens"] == 40 and kinds_of(x)["five_hour"] == 100.0)

    # an old record copied today must not hide later limits in a file last changed three days ago
    with tempfile.TemporaryDirectory() as home:
        write(os.path.join(home, ".codex", "sessions", "rollout-copied.jsonl"), codex_line(5, 5, lim_early, ts=AGO_6D) + "\n")
        write(os.path.join(home, ".codex", "sessions", "rollout-later.jsonl"), codex_line(5, 5, lim_late, ts=AGO_3D) + "\n", mtime=NOW - 3 * 86400)
        x = run(home)["codex"]
        check("codex: the later event wins even when its file is older -> weekly 47", x is not None and kinds_of(x).get("seven_day") == 47.0)

    # broken or empty later events do not push out a good earlier one
    with tempfile.TemporaryDirectory() as home:
        bad = {"limit_id": "codex", "primary": {"used_percent": "bad", "window_minutes": 300, "resets_at": IN_2H}, "secondary": None}
        write(os.path.join(home, ".codex", "sessions", "rollout-a.jsonl"), "\n".join([
            codex_line(10, 10, lim_early, ts=T_EARLY),
            codex_line(20, 10, bad, ts=T_LATE),
        ]) + "\n")
        write(os.path.join(home, ".codex_ext", "sessions", "rollout-b.jsonl"),
              codex_line(5, 5, {"limit_id": "premium", "primary": None, "secondary": None}) + "\n")
        x = run(home)["codex"]
        check("codex: a broken percent and an empty premium event are skipped -> 5h 12, weekly 33", x is not None and kinds_of(x) == {"five_hour": 12.0, "seven_day": 33.0})

    # reset times
    with tempfile.TemporaryDirectory() as home:
        lim = {"limit_id": "codex", "primary": {"used_percent": 90, "window_minutes": 300, "resets_at": AGO_1H},
               "secondary": {"used_percent": 60, "window_minutes": 10080, "resets_at": IN_4D}}
        write(os.path.join(home, ".codex", "sessions", "rollout-a.jsonl"), codex_line(5, 5, lim, ts=AGO_3D) + "\n", mtime=NOW - 3 * 86400)
        x = run(home)["codex"]
        five = [l for l in (x or {}).get("limits", []) if l["kind"] == "five_hour"]
        check("codex: a 5-hour window past its reset is kept with that reset time (the band draws 0%), weekly stays",
              len(five) == 1 and not five[0].get("none") and five[0]["resetsAt"] is not None and kinds_of(x).get("seven_day") == 60.0)
    with tempfile.TemporaryDirectory() as home:
        lim = {"limit_id": "codex", "primary": {"used_percent": 90, "window_minutes": 300, "resets_at": AGO_2H},
               "secondary": {"used_percent": 60, "window_minutes": 10080, "resets_at": AGO_1H}}
        write(os.path.join(home, ".codex", "sessions", "rollout-a.jsonl"), codex_line(5, 5, lim, ts=AGO_3D) + "\n", mtime=NOW - 3 * 86400)
        x = run(home)["codex"]
        check("codex: no limits when every window has reset", x is not None and x["limits"] == [])
    with tempfile.TemporaryDirectory() as home:
        lim = {"limit_id": "codex", "primary": {"used_percent": 20, "window_minutes": 300, "resets_at": IN_2H},
               "secondary": {"used_percent": 60, "window_minutes": 10080}}
        write(os.path.join(home, ".codex", "sessions", "rollout-a.jsonl"), codex_line(5, 5, lim, ts=AGO_3D) + "\n", mtime=NOW - 3 * 86400)
        x = run(home)["codex"]
        check("codex: an old weekly value with no reset time is dropped, and not marked none",
              x is not None and kinds_of(x) == {"five_hour": 20.0} and nones(x) == [])

    # none: a window the service does not have
    with tempfile.TemporaryDirectory() as home:
        lim = {"limit_id": "codex", "primary": None, "secondary": {"used_percent": 60, "window_minutes": 10080, "resets_at": IN_4D}}
        write(os.path.join(home, ".codex", "sessions", "rollout-a.jsonl"), codex_line(5, 5, lim) + "\n")
        out = run(home, gemini_rows=[["seven_day", 40.0, IN_4D], ["five_hour", "none", None]])
        check("codex: primary null next to a good weekly -> 5-hour none", nones(out["codex"]) == ["five_hour"] and kinds_of(out["codex"]) == {"seven_day": 60.0})
        check("gemini: a cached none row is passed on", nones(out["gemini"]) == ["five_hour"] and kinds_of(out["gemini"]) == {"seven_day": 40.0})
    with tempfile.TemporaryDirectory() as home:
        lim = {"limit_id": "codex", "primary": {"used_percent": "bad"}, "secondary": {"used_percent": 60, "window_minutes": 10080, "resets_at": IN_4D}}
        write(os.path.join(home, ".codex", "sessions", "rollout-a.jsonl"), codex_line(5, 5, lim) + "\n")
        x = run(home)["codex"]
        check("codex: an unreadable 5-hour value is unknown, not none", x is not None and nones(x) == [] and kinds_of(x) == {"seven_day": 60.0})

    # agy '/usage' parsing (imports the functions without running the script body)
    src = open(SCRIPT, encoding="utf-8").read().split("\nprint(json.dumps(")[0]
    mod = {}
    exec(compile(src, SCRIPT, "exec"), mod)
    parse = mod["parse_gemini_usage"]
    check("gemini: weekly line only -> 5-hour none",
          parse("Gemini Models\tWeekly Limit Remaining\t30%\t2026-12-20T03:35:22Z\n") == [["seven_day", 70.0, "2026-12-20T03:35:22Z"], ["five_hour", "none", None]])
    check("gemini: a 5-hour line with a broken number is unknown, not none",
          parse("Gemini Models\tFive Hour Limit Remaining\t??\tx\nGemini Models\tWeekly Limit Remaining\t30%\tz\n") == [["seven_day", 70.0, "z"]])
    check("gemini: nothing readable -> no rows", parse("Other Models\tWeekly Limit Remaining\t30%\tz\n") == [])

    print("failures:", len(fails)) if fails else print("0 failures: all passed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
