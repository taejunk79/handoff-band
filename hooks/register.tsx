import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { CliUsage, Ctx, Limit, Phase, Spend } from '../types'

const usage = atom({ plugin: 'handoff-band', key: 'usage' } as const, null)
const phase = atom({ plugin: 'handoff-band', key: 'phase' } as const, 'idle')
const isBusy = atom({ plugin: 'handoff-band', key: 'isBusy' } as const, false)
const ctx = atom({ plugin: 'handoff-band', key: 'ctx' } as const, null)

// 인계 메모 위치(세션 작업 폴더 기준). 다른 곳에 두려면 이 값을 고친다 — README '고쳐 쓸 곳'
const MEMO = '작업로그/세션인계.md'
const NONCE_KEY = 'handoff-band.nonce'
const RESUME_KEY = 'handoff-band.resume'

// 막대 기준(%): CAUTION 이상이면 '단계 끝나면 인계', URGENT 이상이면 '지금 인계 권장'
const CAUTION = 50
const URGENT = 70
const BAR_CELLS = 30
// 첫 줄이 좁은 띠에서 잘리지 않게(0.2.2): 막대는 자리만큼 줄고, 띠가 NARROW칸보다 좁으면 버튼을 다음 줄로 내린다
const MIN_BAR_CELLS = 8
const ROW1_TEXT_CELLS = 34 // 인계 시점 · % · 170k / 1.0M · 여유 와 사이 칸(터미널)
const ACTION_CELLS = 20 // 인계 후 클리어 버튼과 앞 칸(터미널)
const NARROW_TERM = ROW1_TEXT_CELLS + MIN_BAR_CELLS + ACTION_CELLS
const NARROW_GUI = 52
const TIGHT = ROW1_TEXT_CELLS + MIN_BAR_CELLS // 이보다 좁으면 토큰·판정 글이 막대 아래로 내려간다

const handoffPrompt = (nonce: string) =>
  [
    '[인계 후 클리어] 이 대화를 곧 /clear 합니다. 대화에만 있고 파일에 없는 내용이 하나도 사라지지 않게 인계 메모를 남기세요.',
    '',
    `- 위치: ${MEMO} 맨 위에 오늘 날짜·시각을 제목으로 새 메모를 추가합니다. 이전 메모는 지우지 않습니다. 폴더나 파일이 없으면 만듭니다.`,
    '- 항목(해당 없으면 "없음"으로 적음):',
    '  1. 작품·사용 스킬·현재 단계(회차·장·단락 범위)',
    '  2. 끝난 것(산출 파일 경로 포함)',
    '  3. 다음 할 일(바로 시작할 첫 단계부터 순서대로)',
    '  4. 확정된 결정과 그 이유: 아직 파일에 기록되지 않은 것 전부(용어·인명·표기·문체·판정 기준 등)',
    '  5. 검토했다가 기각한 안과 기각 이유',
    '  6. 결론 나지 않은 고민·열린 질문, 사용자께 여쭤야 할 것',
    '  7. 사용자의 지시·선호(말투, 진행 방식, 모델·강도 지정 등)',
    '  8. 진행 중이던 변경: 반쯤 고친 파일, 반영 대기 목록',
    '  9. 참고 파일(경로·단락 번호)과 다음 대화가 먼저 다시 읽어야 할 것',
    '- 다 쓴 뒤 이 대화를 처음부터 다시 훑어, 위 항목에서 빠진 결정·고민·지시가 없는지 점검하고 찾으면 보충합니다.',
    `- 점검까지 끝나면 메모 맨 끝에 다음 한 줄을 그대로 넣습니다: <!-- 인계완료 ${nonce} -->`,
    '- 인계할 내용이 거의 없어도 그 사실을 적고 같은 줄을 넣습니다.',
    "- 답변은 '인계 메모 작성 완료' 한 줄로 끝냅니다.",
  ].join('\n')

const fmtTokens = (n: number) =>
  n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}k` : `${n}`

const fmt = (s: Spend | null) =>
  s === null ? '기록 없음' : s.cost !== null ? `$${s.cost.toFixed(2)} (${fmtTokens(s.tokens)})` : fmtTokens(s.tokens)

type UsageReading = {
  context: { tokens?: number; window: number; percent?: number }
  rateLimits: { kind: string; percentUsed: number; resetsAt?: string }[]
  cost?: { usd: number }
}
const toCtx = (u: UsageReading): Ctx => ({
  percent: u.context.percent ?? null,
  tokens: u.context.tokens ?? null,
  window: u.context.window,
  limits: u.rateLimits.map(r => ({ kind: r.kind, percentUsed: r.percentUsed, resetsAt: r.resetsAt ?? null })),
  costUsd: u.cost?.usd ?? null,
})

const LIMIT_NAMES: Record<string, string> = { five_hour: '5-hour', seven_day: 'Weekly' }
// 서비스 줄에서 늘 같은 순서·같은 자리에 그리는 한도(세로 열을 맞춘다)
const SLOT_KINDS = ['five_hour', 'seven_day']

let refreshing = false
let lastRefresh = 0
let starting = false // '인계 후 클리어'를 겹쳐 누르면 한 번만 시작한다
// 사용량 스크립트를 돌릴 Python. 처음 성공한 이름을 기억한다(python이 없고 python3만 있는 환경 대비)
const PYTHONS = ['python', 'python3', 'py']
let python: string | null = null

async function refresh($: EngineInterface) {
  if (refreshing) return
  refreshing = true
  try {
    const now = await $.clock.now()
    for (const exe of python === null ? PYTHONS : [python]) {
      let out: { exitCode: number; stdout: string }
      try {
        out = await $.process.run([exe, '-I', `${$.plugin.root}/scripts/cli_usage.py`], { timeoutMs: 60000 })
      } catch {
        continue // 이 이름의 실행 파일이 없다
      }
      if (out.exitCode !== 0) continue
      const parsed = JSON.parse(out.stdout.trim()) as Omit<CliUsage, 'at'>
      python = exe
      await update($, usage, () => ({ ...parsed, at: now }))
      break
    }
    lastRefresh = now
  } catch {
    // 사용량을 못 읽어도 표시줄의 나머지는 그대로 둔다
  } finally {
    refreshing = false
  }
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const result = await next(e)
    // 새 대화는 늘 대기 상태로 시작한다(클리어 뒤 '클리어하는 중'이 남지 않게)
    await update($, phase, () => 'idle' as Phase)
    await update($, isBusy, () => false)
    starting = false
    void refresh($)
    try {
      const u = await $.session.usage()
      await update($, ctx, () => toCtx(u))
    } catch {
      // 첫 응답 전에는 수치가 없을 수 있다: session.measure가 채운다
    }
    $.clock.every(5 * 60 * 1000, () => void refresh($))
    if ((await $.store.get(RESUME_KEY)) === true) {
      try {
        await $.prompt.fill({ text: `${MEMO}의 맨 위 인계 메모를 읽고 이어서 진행해줘.` })
        await $.store.set(RESUME_KEY, false) // 채운 뒤에 지운다: 채우기가 실패하면 다음 시작 때 다시 채운다
      } catch {
        // 입력창을 못 채웠다
      }
    }
    return result
  })

  // 응답마다 컨텍스트 채움·구독 한도가 바뀌면 막대를 다시 그린다
  on('session.measure', async ($, e, next) => {
    await update($, ctx, () => toCtx(e))
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    // 표시용 상태를 못 적어도 사용자의 입력 전송은 막지 않는다
    await update($, isBusy, () => true).catch(() => {})
    try {
      return await next(e)
    } catch (err) {
      await update($, isBusy, () => false).catch(() => {}) // 제출이 실패하면 '작업 중'에 묶이지 않게
      throw err
    }
  })

  on('turn.complete', async ($, e, next) => {
    const result = await next(e)
    if (e.agentId !== undefined) return result

    await update($, isBusy, () => false)
    if ((await $.clock.now()) - lastRefresh > 60 * 1000) void refresh($)

    if ((await read($, phase)) !== 'writing') return result

    const nonce = (await $.store.get(NONCE_KEY)) as string | undefined
    let done = false
    try {
      const text = await $.fs.read(`${await $.session.cwd()}/${MEMO}`)
      done = nonce !== undefined && text.includes(`<!-- 인계완료 ${nonce} -->`) // 주석 한 줄 전체로 확인(앞부분만 같은 번호는 아님)
    } catch {
      done = false
    }

    if (!done || e.isAborted) {
      await update($, phase, () => 'idle' as Phase)
      $.ui.toast('인계 메모의 완료 표시를 찾지 못해 클리어하지 않았습니다. 메모를 확인해 주세요.')
      return result
    }

    await update($, phase, () => 'clearing' as Phase)
    await $.store.set(RESUME_KEY, true)
    $.ui.toast('인계 메모를 확인했습니다. 대화를 클리어합니다.')
    $.clock.after(800, async () => {
      // 그사이 다른 작업이 시작됐거나 상태가 바뀌었으면 클리어하지 않는다
      if ((await read($, phase)) !== 'clearing' || (await read($, isBusy))) {
        await $.store.set(RESUME_KEY, false)
        await update($, phase, () => 'idle' as Phase)
        $.ui.toast('그사이 새 작업이 시작되어 클리어하지 않았습니다. 인계 메모는 저장되어 있습니다.')
        return
      }
      $.command.run({ command: 'clear' }).catch(async () => {
        await $.store.set(RESUME_KEY, false)
        await update($, phase, () => 'idle' as Phase)
        $.ui.toast('클리어를 실행하지 못했습니다. 인계 메모는 저장되어 있으니 /clear 를 직접 입력해 주세요.')
      })
    })
    return result
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (e.props.hasSurvey) return next(e)

    const { Box, Button, Text } = $.ui.resolve(e)
    const u = await read($, usage)
    const p = await read($, phase)
    const busy = await read($, isBusy)
    const c = await read($, ctx)

    const start = async () => {
      if (starting) return
      starting = true
      try {
        if ((await read($, isBusy)) || (await read($, phase)) !== 'idle') {
          $.ui.toast('작업이 끝난 뒤에 눌러 주세요.')
          return
        }
        const nonce = `${await $.clock.now()}`
        await $.store.set(NONCE_KEY, nonce)
        await update($, phase, () => 'writing' as Phase)
        try {
          await $.prompt.submit({ text: handoffPrompt(nonce) })
        } catch {
          await update($, phase, () => 'idle' as Phase)
          $.ui.toast('인계 요청을 보내지 못했습니다. 다시 눌러 주세요.')
        }
      } finally {
        starting = false
      }
    }

    // 1행: 인계 시점 · 막대 · % · 토큰 · 멘트(막대 바로 뒤에 붙인다) ……… 버튼
    // 2행부터: 서비스마다 한 줄. 5시간·주간 한도 막대만 보인다(오늘 토큰 수는 0.2.1에서 뺐다 — 한도는 막대가 정본)
    // 막대는 그림을 그릴 수 있는 화면에서는 얇고 둥근 SVG, 터미널에서는 색 칸
    const table = $.ui.resolve(e)
    const Svg = 'Svg' in table ? table.Svg : undefined
    const HEX = { error: '#e5534b', warning: '#e5a50a', normal: '#5a9cf0' } as const
    type Tone = keyof typeof HEX
    const toneOf = (v: number, caution: number, urgent: number): Tone =>
      v >= urgent ? 'error' : v >= caution ? 'warning' : 'normal'
    const themeOf = (t: Tone) => (t === 'normal' ? undefined : t)

    const mkBar = (value: number, px: number, cells: number, t: Tone, alt: string, fluid = false) => {
      if (Svg !== undefined) {
        const fill = value <= 0 ? 0 : Math.max(6, Math.min(px, (px * value) / 100))
        // 25%·50%·75% 자리에 막대 안쪽으로만 들어가는 가는 홈(막대가 네 칸으로 나뉘어 보인다)
        const ticks = [25, 50, 75]
          .map(q => `<rect x="${(px * q) / 100 - 0.75}" y="2" width="1.5" height="6" fill="#000" fill-opacity="0.45"/>`)
          .join('')
        const source =
          `<svg xmlns="http://www.w3.org/2000/svg" width="${px}" height="10" viewBox="0 0 ${px} 10">` +
          `<rect y="2" width="${px}" height="6" rx="3" fill="#888" fill-opacity="0.3"/>` +
          (fill > 0 ? `<rect y="2" width="${fill}" height="6" rx="3" fill="${HEX[t]}"/>` : '') +
          ticks +
          '</svg>'
        if (fluid) {
          const stretched = source.replace('viewBox=', 'preserveAspectRatio="none" viewBox=')
          return (
            <Box flexShrink={1} minWidth={MIN_BAR_CELLS}>
              <Svg source={stretched} alt={alt} height={10} />
            </Box>
          )
        }
        return <Svg source={source} alt={alt} width={px} height={10} />
      }
      const k = value <= 0 ? 0 : Math.max(1, Math.min(cells, Math.round((value / 100) * cells)))
      return (
        <Box width={cells} height={1} backgroundColor="promptBorder">
          {k > 0 ? <Box width={k} height={1} backgroundColor={themeOf(t) ?? 'suggestion'} /> : null}
        </Box>
      )
    }

    const pct = c?.percent ?? null
    const level = pct === null ? 'none' : pct >= URGENT ? 'urgent' : pct >= CAUTION ? 'caution' : 'ok'
    const ctxTone: Tone = pct === null ? 'normal' : toneOf(pct, CAUTION, URGENT)
    const alertColor = themeOf(ctxTone)
    // 띠 폭(칸). 값이 없는 화면에서는 지금처럼 한 줄·30칸
    const cols = typeof e.props.bodyColumns === 'number' && e.props.bodyColumns > 0 ? e.props.bodyColumns : null
    const narrow = cols !== null && cols < (Svg !== undefined ? NARROW_GUI : NARROW_TERM)
    const tight = cols !== null && cols < TIGHT
    const barCells =
      cols === null
        ? BAR_CELLS
        : Math.max(MIN_BAR_CELLS, Math.min(BAR_CELLS, cols - ROW1_TEXT_CELLS - (narrow ? 0 : ACTION_CELLS)))
    const verdict = level === 'urgent' ? '인계' : level === 'caution' ? '중간' : level === 'ok' ? '여유' : ''

    const action =
      p === 'writing' ? (
        <Text size="footnote" dimColor>인계 메모 작성·점검 중…</Text>
      ) : p === 'clearing' ? (
        <Text size="footnote" dimColor>클리어하는 중…</Text>
      ) : busy ? (
        <Text size="footnote" dimColor>작업 중</Text>
      ) : (
        <Button
          key="handoff"
          label="인계 후 클리어"
          variant={level === 'urgent' ? 'primary' : 'secondary'}
          onPress={start}
        >
          <Text size="footnote">인계 후 클리어</Text>
        </Button>
      )

    // 초기화까지 남은 시간: "3h 36m", "3d 17h"
    const now = await $.clock.now()
    const left = (iso: string | null) => {
      if (iso === null) return ''
      const ms = Date.parse(iso) - now
      if (!Number.isFinite(ms) || ms <= 0) return ''
      const min = Math.floor(ms / 60000)
      const d = Math.floor(min / 1440)
      const h = Math.floor((min % 1440) / 60)
      return d > 0 ? `${d}d ${h}h` : h > 0 ? `${h}h ${min % 60}m` : `${min}m`
    }

    const limits = c?.limits ?? []
    const hasSpend = (x: Spend | null | undefined): boolean => x !== null && x !== undefined && x.tokens > 0

    // 서비스 한 줄: [이름] [5-hour 막대 % 남은 시간 · Weekly 막대 % 남은 시간 · 덧붙임]. 보여 줄 것이 없으면 줄을 만들지 않는다
    // 5-hour·Weekly는 줄마다 같은 자리에 오게 칸을 고정한다: 한쪽 값이 없어도 자리를 비워 두고('–'), % 와 남은 시간 칸은 폭을 맞춘다
    // 초기화 시각이 지난 한도는 옛 값 대신 0%로 그린다. 폭이 모자라면 묶음째 다음 줄로 내려간다(이름 칸 아래는 비워 둔다)
    const serviceRow = (label: string, all: Limit[], tail: string) => {
      if (all.length === 0 && tail === '') return null
      const slots: { kind: string; l: Limit | null }[] =
        all.length === 0
          ? []
          : [
              ...SLOT_KINDS.map(kind => ({ kind, l: all.find(x => x.kind === kind) ?? null })),
              ...all.filter(x => !SLOT_KINDS.includes(x.kind)).map(x => ({ kind: x.kind, l: x })),
            ]
      return (
        <Box alignItems="center" columnGap="md" width="100%">
          <Box minWidth={7} flexShrink={0}>
            <Text size="footnote">{label}</Text>
          </Box>
          <Box alignItems="center" columnGap="md" rowGap="xs" flexGrow={1} flexWrap="wrap">
            {slots.map(({ kind, l }) => {
              const expired = l !== null && l.resetsAt !== null && Date.parse(l.resetsAt) <= now
              const used = l === null ? null : expired ? 0 : l.percentUsed
              const t = toneOf(used ?? 0, 60, 85)
              const name = LIMIT_NAMES[kind] ?? kind
              const rest = l === null || expired ? '' : left(l.resetsAt)
              const alt = used === null ? `${label} ${name} limit unknown` : `${label} ${name} limit ${used}% used`
              return (
                <Box key={kind} alignItems="center" columnGap="sm" flexShrink={0}>
                  <Box minWidth={6} flexShrink={0}>
                    <Text dimColor size="caption">
                      {name}
                    </Text>
                  </Box>
                  {mkBar(used ?? 0, 100, 10, t, alt)}
                  <Box minWidth={4} flexShrink={0} justifyContent="flex-end">
                    <Text size="footnote" weight="semibold" tabular color={themeOf(t)} dimColor={used === null}>
                      {used === null ? '–' : `${Math.round(used)}%`}
                    </Text>
                  </Box>
                  <Box minWidth={7} flexShrink={0}>
                    {rest ? (
                      <Text dimColor size="caption">
                        {rest}
                      </Text>
                    ) : null}
                  </Box>
                </Box>
              )
            })}
            {tail ? (
              <Box flexShrink={0}>
                <Text size="footnote" dimColor>{tail}</Text>
              </Box>
            ) : null}
          </Box>
        </Box>
      )
    }

    // '터미널 오늘'은 오늘 읽은 값일 때만 보인다(갱신이 자정 뒤 계속 실패하면 어제 값이 오늘로 남지 않게)
    const sameDay = u !== null && new Date(u.at).toDateString() === new Date(now).toDateString()
    const claudeRow = serviceRow('Claude', limits, sameDay && hasSpend(u?.claude) ? `터미널 오늘 ${fmt(u?.claude ?? null)}` : '')
    const gptRow = serviceRow('GPT', u?.codex?.limits ?? [], '')
    const geminiRow = serviceRow('Gemini', u?.gemini?.limits ?? [], '')
    const divider =
      claudeRow === null && gptRow === null && geminiRow === null ? null : Svg !== undefined ? (
        <Svg
          source={
            '<svg xmlns="http://www.w3.org/2000/svg" width="3000" height="1" viewBox="0 0 3000 1" preserveAspectRatio="none">' +
            '<rect width="3000" height="1" fill="#888" fill-opacity="0.45"/></svg>'
          }
          alt="구분선"
          height={1}
        />
      ) : (
        <Text dimColor wrap="clip">
          {'─'.repeat(200)}
        </Text>
      )

    return (
      <Box flexDirection="column" width="100%" rowGap="xs">
        <Box justifyContent="space-between" alignItems="center" width="100%" columnGap="md">
          <Box alignItems="center" columnGap="md" rowGap="xs" flexShrink={1} flexWrap={tight ? 'wrap' : 'nowrap'}>
            <Box alignItems="center" columnGap="sm" flexShrink={1}>
              <Box flexShrink={0}>
                <Text size="footnote">인계 시점</Text>
              </Box>
              {mkBar(pct ?? 0, 300, barCells, ctxTone, `컨텍스트 ${pct ?? 0}% 사용`, true)}
              <Box flexShrink={0}>
                <Text size="footnote" weight="semibold" tabular color={alertColor}>
                  {pct === null ? '--%' : `${pct}%`}
                </Text>
              </Box>
            </Box>
            <Box alignItems="center" columnGap="md" flexShrink={0}>
              {c && c.tokens !== null ? (
                <Text size="footnote" dimColor tabular>
                  {fmtTokens(c.tokens)} / {fmtTokens(c.window)}
                </Text>
              ) : null}
              {verdict ? (
                <Text size="footnote" weight="semibold" color={alertColor} dimColor={alertColor === undefined}>
                  {verdict}
                </Text>
              ) : null}
            </Box>
          </Box>
          {narrow ? null : <Box flexShrink={0}>{action}</Box>}
        </Box>
        {narrow ? (
          <Box justifyContent="flex-end" width="100%">
            {action}
          </Box>
        ) : null}
        {divider === null ? null : (
          <Box width="100%" paddingY="xs">
            {divider}
          </Box>
        )}
        {claudeRow}
        {gptRow}
        {geminiRow}
      </Box>
    )
  })
}
