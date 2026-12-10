"""cli_usage.py 회귀 시험 — 가짜 홈 폴더에 합성 기록을 두고 스크립트를 돌린다(실제 기록·agy는 쓰지 않는다).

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
    # agy를 부르지 않게 방금 읽은 것처럼 캐시를 미리 둔다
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
            claude_line("cli", "m2", "r2", {"input_tokens": 100, "output_tokens": 0}, spaced=True),  # 띄어 쓴 JSON
            claude_line("cli", "m1", "r1", {"input_tokens": 10, "output_tokens": 5}),  # 같은 응답 중복
            claude_line("claude-desktop", "m3", "r3", {"input_tokens": 999, "output_tokens": 0}),  # 앱 기록은 셈하지 않음
            '{"type":"assistant","entrypoint":"cli","usage":1,"message":[1,2]}',  # 깨진 구조
            '{"type":"assistant","entrypoint":"cli","timestamp":"%s","requestId":"r4","message":{"id":"m4","usage":{"input_tokens":"x","output_tokens":7}}}' % ISO_NOW,
            "not json",
        ]) + "\n")
        cx = os.path.join(home, ".codex", "sessions", "2026", "s.jsonl")
        lim = {"limit_id": "codex", "primary": {"used_percent": 30, "window_minutes": 300, "resets_at": IN_2H},
               "secondary": {"used_percent": 55, "window_minutes": 10080, "resets_at": IN_4D}}
        write(cx, "\n".join([
            codex_line(100, 100, lim),
            codex_line(100, 100),  # 누적값 그대로인 반복 → 0
            codex_line(250, 150),
            codex_line(250, 150, {"limit_id": "premium", "primary": None, "secondary": None}),  # 값 없는 한도는 무시
            '{"timestamp":"%s","payload":{"type":"token_count","info":[]}}' % ISO_NOW,  # 깨진 구조
        ]) + "\n")
        old = os.path.join(home, ".codex", "sessions", "2026", "old.jsonl")  # 사흘 전 파일의 주간 한도(아직 유효)
        write(old, codex_line(5, 5, {"limit_id": "codex", "secondary": {"used_percent": 77, "window_minutes": 10080, "resets_at": IN_4D}}, ts=AGO_3D) + "\n",
              mtime=NOW - 3 * 86400)
        out = run(home)

        c = out["claude"]
        check("claude: 띄어 쓴 JSON 포함, 중복·앱 기록·깨진 줄 제외 → 10+5+100+7 = 122", c is not None and c["tokens"] == 122)
        x = out["codex"]
        check("codex: 누적 증가분 합 → 250", x is not None and x["tokens"] == 250)
        kinds = {l["kind"]: l["percentUsed"] for l in x["limits"]}
        check("codex: 최신 한도 5h 30 · 주간 55", kinds == {"five_hour": 30.0, "seven_day": 55.0})
        g = out["gemini"]
        check("gemini: ~/.gemini 없어도 agy 한도는 나온다", g is not None and len(g["limits"]) == 2)
        check("gemini: 깨진 캐시 행은 건너뛴다", g is not None and {l["kind"] for l in g["limits"]} == {"five_hour", "seven_day"})

    with tempfile.TemporaryDirectory() as home:
        old = os.path.join(home, ".codex", "sessions", "old.jsonl")
        write(old, codex_line(5, 5, {"limit_id": "codex", "secondary": {"used_percent": 77, "window_minutes": 10080, "resets_at": IN_4D}}, ts=AGO_3D) + "\n",
              mtime=NOW - 3 * 86400)
        out = run(home)
        x = out["codex"]
        check("codex: 이틀 넘은 파일의 아직 유효한 주간 한도도 읽는다", x is not None and [l["percentUsed"] for l in x["limits"]] == [77.0])
        check("codex: 오늘이 아닌 토큰은 0", x is not None and x["tokens"] == 0)
        check("claude: 기록 없으면 null", out["claude"] is None)

    print("실패", len(fails), "건" if fails else "— 모두 통과")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
