# handoff-band

Claude Code(데스크톱 앱·터미널)의 입력창 위에 띠를 하나 띄우는 모드입니다.

- **인계 시점 막대** — 지금 대화가 컨텍스트 창을 얼마나 채웠는지 보여 줍니다(50% 이상 '중간', 70% 이상 '인계').
- **인계 후 클리어 버튼** — 누르면 Claude가 인계 메모를 쓰고, 메모가 완성된 것을 확인한 뒤 `/clear` 하고, 새 대화의 입력창에 "인계 메모를 읽고 이어서 진행해줘"를 채워 줍니다.
- **한도 막대** — Claude·GPT(Codex CLI)·Gemini(agy CLI)의 5시간·주간 한도 사용률과 초기화까지 남은 시간.

```
인계 시점 ▇▇▇▇▇▇▇░░░░░░░░░░░░░░ 29%  287k / 1.0M  여유          [인계 후 클리어]
────────────────────────────────────────────────────────────────────────────────
Claude   5-hour ▇▇░░░ 21% 3h 36m   Weekly ▇▇▇░░ 44% 3d 17h
GPT      5-hour ▇▇░░░ 33% 1h 05m   Weekly ░░░░░  5% 6d 19h
Gemini   5-hour ░░░░░  0%          Weekly ▇▇░░░ 29% 1d 23h
```

화면 문구는 한국어입니다(한도 이름 5-hour·Weekly만 영어).

## 필요한 것

| 항목 | 내용 |
|---|---|
| Claude Code | 모드(hooks 모듈, `AbovePrompt` 띠)를 지원하는 버전 |
| Python 3.9 이상 | `python`, `python3`, `py` 가운데 처음 실행되는 것을 씁니다. 표준 라이브러리만 씁니다 |
| Codex CLI (선택) | 있으면 GPT 줄이 나옵니다 |
| agy CLI (선택) | 있으면 Gemini 줄이 나옵니다 |

Windows 11에서 만들고 써 왔습니다. macOS·Linux는 코드에서 경로를 가리지 않게 맞췄지만 실제 기기에서 확인하지는 못했습니다.

## 설치

Claude Code 입력창에서:

```
/plugin marketplace add taejunk79/handoff-band
/plugin install handoff-band@handoff-band
```

셸에서는 한 줄로:

```
claude plugin install handoff-band --marketplace taejunk79/handoff-band
```

마켓플레이스를 추가할지 물으면 `y`로 받아들이고 설치 범위를 고릅니다. 데스크톱 앱에서는 입력창 옆 + → Plugins → Add marketplace에 `taejunk79/handoff-band`를 넣고 Add plugin을 누릅니다. 띠가 바로 나오지 않으면 Claude Code를 다시 시작합니다.

지우려면 `/plugin uninstall handoff-band@handoff-band`.

## 인계 후 클리어가 하는 일

1. 버튼을 누르면 인계 메모를 쓰라는 요청이 Claude에게 갑니다. 메모는 작업 폴더의 `작업로그/세션인계.md` 맨 위에 추가됩니다(앞선 메모는 지우지 않습니다).
2. Claude가 메모 끝에 완료 표시(`<!-- 인계완료 번호 -->`)를 넣으면, 모드가 그 줄을 파일에서 확인합니다.
3. 확인되면 `/clear`를 실행하고, 새 대화 입력창에 이어 하라는 문장을 채웁니다(보내는 것은 직접 합니다).
4. 완료 표시가 없거나, 응답을 중단했거나, 그사이 새 작업이 시작됐으면 클리어하지 않고 알림만 띄웁니다.

인계 메모에는 대화에서 정한 결정·지시가 그대로 적힙니다. 공개 저장소에서 일한다면 `작업로그/`를 `.gitignore`에 넣을지 정해 두세요.

## 숫자의 뜻

- **인계 시점 %** — 앱이 알려 주는 현재 대화의 컨텍스트 사용률입니다.
- **Claude 줄의 한도** — 앱이 알려 주는 구독 한도입니다.
- **Claude 줄의 '터미널 오늘 $… (N)'** — 터미널 Claude Code(`entrypoint`가 `cli`인 기록)를 오늘 쓴 경우에만 나옵니다. N은 입력·출력·캐시 읽기·캐시 쓰기를 모두 더한 **처리 토큰**이고, 금액은 `scripts/cli_usage.py`의 단가표로 셈한 **API 요금 추정치**입니다. 구독 청구액이 아닙니다. 단가표에 없는 모델은 opus 단가로 셈합니다.
- **GPT 줄** — Codex CLI가 세션 기록에 남긴 가장 최근의 한도 값입니다. Codex를 쓰지 않는 동안에는 갱신되지 않습니다.
- **Gemini 줄** — 30분에 한 번 `agy --print /usage`를 실행해 읽습니다.
- 초기화 시각이 지난 한도는 옛 값 대신 0%로 그립니다. 새 값을 읽을 때까지의 어림입니다.
- 사용량은 5분마다, 그리고 응답이 끝날 때(1분에 한 번까지) 다시 읽습니다.

## 읽고 쓰는 곳

읽기만 합니다.

- `~/.claude/projects/**/*.jsonl` — 터미널 Claude Code 기록(최근 이틀 안에 바뀐 파일, 모든 프로젝트)
- `~/.codex/sessions/**/*.jsonl` — Codex 세션 기록(토큰은 최근 이틀, 한도는 최근 8일)
- `~/.gemini/tmp/*/chats/*.json` — Gemini CLI 기록

씁니다.

- 작업 폴더의 `작업로그/세션인계.md` — 버튼을 눌렀을 때 Claude가 씁니다.
- 캐시 폴더의 `handoff-band/gemini-usage.json` — agy로 읽은 한도 값(Windows `%LOCALAPPDATA%`, 그 밖에는 `$XDG_CACHE_HOME` 또는 `~/.cache`).

실행하는 외부 프로그램은 Python(위 스크립트)과 agy(`/usage` 조회, 빈 임시 폴더에서) 둘입니다. 이 모드가 직접 네트워크로 보내는 것은 없습니다. agy는 자기 계정으로 한도를 조회합니다.

## 고쳐 쓸 곳

설정 화면은 없습니다. 값을 바꾸려면 파일을 고칩니다.

| 바꿀 것 | 위치 |
|---|---|
| 인계 메모 경로 | `hooks/register.tsx`의 `MEMO` |
| 인계 메모에 적을 항목 | `hooks/register.tsx`의 `handoffPrompt` (지금 항목은 번역·편집 작업에 맞춰져 있습니다) |
| 컨텍스트 막대 기준(50·70%) | `hooks/register.tsx`의 `CAUTION`, `URGENT` |
| 한도 막대 색 기준(60·85%) | `hooks/register.tsx`의 `toneOf(used ?? 0, 60, 85)` |
| 비용 단가표 | `scripts/cli_usage.py`의 `PRICES` |
| agy 조회 간격(30분) | `scripts/cli_usage.py`의 `GEMINI_EVERY` |

## 개발

```
python tests/test_cli_usage.py     # 합성 기록으로 집계 시험(실제 기록·agy는 쓰지 않음)
claude plugin validate .
```

`tsconfig.json`은 앱의 모드 개발 도구가 `.claude-plugin/types/`에 두는 타입 설정을 가리킵니다. 그 폴더는 저장소에 없고, 모드를 실행하는 데는 필요하지 않습니다.

## 알려진 한계

- 데스크톱 앱의 띠 폭이 52칸(터미널 62칸)보다 좁으면 버튼이 다음 줄로 내려갑니다.
- Codex·Gemini의 기록 형식이나 `agy /usage` 출력이 바뀌면 그 줄이 사라질 수 있습니다(띠의 나머지는 그대로 나옵니다).
- 기록 폴더를 기본 위치(`~/.claude`, `~/.codex`, `~/.gemini`)가 아닌 곳에 두는 설정은 따르지 않습니다.

## 라이선스

MIT — `LICENSE`
