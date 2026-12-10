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


def run(home):
    env = dict(os.environ, HOME=home, USERPROFILE=home, LOCALAPPDATA=os.path.join(home, "cache"),
               XDG_CACHE_HOME=os.path.join(home, "cache"), PATH="")
    # pre-seed the cache as if just read, so agy is not called
    write(os.path.join(home, "cache", "handoff-band", "gemini-usage.json"),
          json.dumps({"at": NOW, "rows": [["five_hour", 12.0, IN_2H], ["seven_day", 40.0, IN_4D], {}, ["x"]]}))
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
        check("codex: reads a still-valid weekly limit from a file older than two days", x is not None and [l["percentUsed"] for l in x["limits"]] == [77.0])
        check("codex: tokens not from today are 0", x is not None and x["tokens"] == 0)
        check("claude: null when there are no records", out["claude"] is None)

    print("failures:", len(fails)) if fails else print("0 failures: all passed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
