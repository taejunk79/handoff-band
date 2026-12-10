"""오늘(로컬 날짜) 쓴 토큰과 5시간·주간 한도: 터미널 Claude Code, Codex CLI, agy(Gemini). JSON 한 줄로 출력한다.

읽기만 한다: ~/.claude/projects/**/*.jsonl, ~/.codex/sessions/**/*.jsonl, ~/.gemini/tmp/*/chats/*.json,
그리고 agy가 있으면 30분에 한 번 `agy --print /usage`. 기록 한 줄이 깨져 있어도 그 줄만 건너뛴다.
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
SINCE = NOW - 2 * 86400  # 오늘 토큰: 이틀 안에 바뀐 파일만 읽는다
LIMIT_SINCE = NOW - 8 * 86400  # 한도: 주간 창(7일)이 아직 살아 있을 수 있는 파일까지

# 비용 추정용 API 단가(USD / 100만 토큰: 입력, 출력). 구독 청구액이 아니다. 모르는 모델은 opus 단가로 셈한다.
PRICES = [("fable", 10.0, 50.0), ("mythos", 10.0, 50.0), ("opus", 5.0, 25.0),
          ("sonnet", 3.0, 15.0), ("haiku", 1.0, 5.0)]


def num(x):
    """유한한 0 이상 숫자만 받는다(불리언·문자열·NaN은 0)."""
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
    out.sort(reverse=True)  # 새 파일부터
    return out


def lines(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            yield from fh
    except OSError:
        return  # 한 파일을 못 열어도 나머지는 읽는다


def claude_cli():
    tokens, cost, seen, found = 0, 0.0, set(), False
    files = glob.glob(os.path.join(HOME, ".claude", "projects", "**", "*.jsonl"), recursive=True)
    for _t, f in recent(files, SINCE):
        for line in lines(f):
            if '"usage"' not in line or '"cli"' not in line:  # 빠른 거르기. 판정은 해석한 뒤 entrypoint 값으로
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


def codex_limits(rate_limits, event_ts):
    """Codex token_count 이벤트의 rate_limits를 표시줄 형식으로 바꾼다. 초기화 시각이 지난 값은 버린다."""
    out = []
    if not isinstance(rate_limits, dict):
        return out
    for slot, default_kind in (("primary", "five_hour"), ("secondary", "seven_day")):
        w = rate_limits.get(slot)
        if not isinstance(w, dict):
            continue
        try:
            used = float(w.get("used_percent"))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(used):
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
        if reset is not None and reset <= time.time():
            continue
        if reset is None and kind == "seven_day" and event_ts is not None and event_ts < SINCE:
            continue  # 초기화 시각을 모르는 오래된 값은 쓰지 않는다
        iso = dt.datetime.fromtimestamp(reset, dt.timezone.utc).isoformat() if reset else None
        out.append({"kind": kind, "percentUsed": round(max(0.0, min(100.0, used)), 1), "resetsAt": iso})
    return out


def usable(rl):
    """표시할 일반 한도(limit_id가 codex이거나 없음)이고 5시간·주간 가운데 하나라도 값이 있는 rate_limits인가.
    값 없는 이벤트(예: limit_id premium, primary·secondary가 null)가 가장 늦게 와도 막대를 지우지 않게 한다."""
    if not isinstance(rl, dict) or rl.get("limit_id") not in (None, "codex"):
        return False
    return any(isinstance(rl.get(s), dict) and rl[s].get("used_percent") is not None for s in ("primary", "secondary"))


def codex():
    base = os.path.join(HOME, ".codex")
    if not os.path.isdir(base):
        return None
    tokens = 0
    latest_ts, latest_limits = -1.0, None
    rollouts = glob.glob(os.path.join(base, "sessions", "**", "*.jsonl"), recursive=True)
    for mtime, f in recent(rollouts, LIMIT_SINCE):
        if mtime < SINCE and latest_limits is not None:
            break  # 오늘 토큰은 이틀 안의 파일에만 있고, 한도는 이미 찾았다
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
            # 이번 이벤트로 늘어난 양 = 세션 누적값의 증가분(같은 누적값이 다시 오면 0). 누적값이 없으면 last를 쓴다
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


GEMINI_EVERY = 30 * 60  # agy를 부르는 간격(초). 한 번 띄우는 데 6초쯤 걸리고 한도는 천천히 움직여서 띠의 5분 주기보다 드물게 부른다
GEMINI_KINDS = {"five hour": "five_hour", "weekly": "seven_day"}


def cache_dir():
    """이 사용자만 쓰는 캐시 폴더(공유 임시 폴더를 쓰지 않는다)."""
    root = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME") or os.path.join(HOME, ".cache")
    d = os.path.join(root, "handoff-band")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def parse_gemini_usage(text):
    """agy '/usage' 출력(탭으로 나뉜 줄: 묶음, '… Limit Remaining', 남은 %, 초기화 시각)에서 Gemini 묶음만 [kind, 쓴 %, 초기화 ISO]로."""
    rows = []
    for line in text.splitlines():
        parts = [x.strip() for x in line.split("\t")]
        if len(parts) < 3 or parts[0].lower() != "gemini models":
            continue
        m = re.match(r"(five hour|weekly) limit remaining$", parts[1].lower())
        if not m:
            continue
        try:
            remaining = float(parts[2].rstrip("%"))
        except ValueError:
            continue
        if not math.isfinite(remaining):
            continue
        rows.append([GEMINI_KINDS[m.group(1)], round(max(0.0, min(100.0, 100.0 - remaining)), 1), parts[3] if len(parts) > 3 else None])
    return rows


def read_agy_usage():
    exe = shutil.which("agy") or os.path.join(HOME, "AppData", "Local", "agy", "bin", "agy.exe")
    if not os.path.exists(exe):
        return []
    work = None
    try:
        work = tempfile.mkdtemp(prefix="agy-", dir=cache_dir())  # 빈 전용 폴더에서 부른다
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
    """Gemini 5시간·주간 한도. GEMINI_EVERY 안에는 적어 둔 값을 쓰고, 지났으면 agy를 한 번 부른다. 못 읽으면 빈 목록(줄이 안 보인다)."""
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
        if cache:  # 못 읽었어도 시각을 적어 둔다: 실패가 이어질 때 5분마다 agy를 띄우지 않게
            try:
                fd, tmp = tempfile.mkstemp(dir=os.path.dirname(cache), suffix=".tmp")
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump({"at": NOW, "rows": rows}, fh)
                os.replace(tmp, cache)  # 한 번에 바꿔 끼운다(동시에 돌아도 반쯤 쓴 파일을 읽지 않게)
            except OSError:
                pass
    out = []
    for row in rows:
        try:
            kind, used, iso = row[0], float(row[1]), row[2]
        except (IndexError, KeyError, TypeError, ValueError):
            continue
        if kind not in ("five_hour", "seven_day") or not math.isfinite(used):
            continue
        reset = to_epoch(iso) if iso else None
        if reset is not None and reset < 86400:  # 1970-01-01 = 아직 시작하지 않은 창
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
    limits = gemini_limits()  # agy 한도는 ~/.gemini가 없어도 읽는다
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
