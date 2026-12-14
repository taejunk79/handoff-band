import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { CliUsage, Ctx, Limit, Phase, Spend } from '../types'

const usage = atom({ plugin: 'handoff-band', key: 'usage' } as const, null)
const phase = atom({ plugin: 'handoff-band', key: 'phase' } as const, 'idle')
const isBusy = atom({ plugin: 'handoff-band', key: 'isBusy' } as const, false)
const ctx = atom({ plugin: 'handoff-band', key: 'ctx' } as const, null)

// Handoff note location, relative to the session's working folder. Change it here to keep notes elsewhere (README: Customizing)
const MEMO = 'worklog/session-handoff.md'
const NONCE_KEY = 'handoff-band.nonce'
const RESUME_KEY = 'handoff-band.resume'

// Bar thresholds (%): at CAUTION or above, hand off when the current step ends; at URGENT or above, hand off now
const CAUTION = 50
const URGENT = 70
const BAR_CELLS = 30
// Keep the first row from being cut off in a narrow band (0.2.2): the bar shrinks to fit, and below NARROW cells the button moves to the next row
const MIN_BAR_CELLS = 8
const ROW1_TEXT_CELLS = 34 // Handoff · % · 170k / 1.0M · verdict, plus gaps (terminal)
const ACTION_CELLS = 20 // Handoff & clear button and the gap before it (terminal)
const NARROW_TERM = ROW1_TEXT_CELLS + MIN_BAR_CELLS + ACTION_CELLS
const NARROW_GUI = 52
const TIGHT = ROW1_TEXT_CELLS + MIN_BAR_CELLS // Narrower than this, the token count and verdict wrap below the bar

const handoffPrompt = (nonce: string) =>
  [
    '[Handoff & clear] This conversation is about to be cleared with /clear. Write a handoff note so that nothing that exists only in this conversation, and not in any file, is lost.',
    '',
    `- Location: add a new note at the top of ${MEMO}, titled with today's date and time. Do not delete earlier notes. Create the folder or file if it does not exist.`,
    '- Sections (write "None" where nothing applies):',
    '  1. The task, the skills in use, and the current stage (range of files, chapters or sections)',
    '  2. What is done (including paths of output files)',
    '  3. What to do next, in order, starting with the first step to take',
    '  4. Decisions made and why: everything not yet recorded in a file (terms, names, spelling, style, criteria and so on)',
    '  5. Options considered and rejected, and why',
    '  6. Unresolved concerns, open questions, and anything to ask the user',
    "  7. The user's instructions and preferences (tone, way of working, chosen model or effort and so on)",
    '  8. Changes in progress: half-edited files, pending lists',
    '  9. Reference files (paths, paragraph numbers) and what the next conversation should reread first',
    '- When done, skim this conversation again from the start, check that no decision, concern or instruction is missing from the sections above, and add any you find.',
    `- After that check, put this exact line at the very end of the note: <!-- handoff-done ${nonce} -->`,
    '- Even if there is little to hand off, say so and add the same line.',
    "- End your reply with one line: 'Handoff note written.'",
  ].join('\n')

const fmtTokens = (n: number) =>
  n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}k` : `${n}`

const fmt = (s: Spend | null) =>
  s === null ? 'no records' : s.cost !== null ? `$${s.cost.toFixed(2)} (${fmtTokens(s.tokens)})` : fmtTokens(s.tokens)

type UsageReading = {
  context: { tokens?: number; window: number; percent?: number }
  rateLimits: { kind: string; percentUsed: number; resetsAt?: string }[]
  cost?: { usd: number }
}
// Where auto-compaction runs, in tokens: null when it is off or not yet read. The bar measures against this when it is
// below the model's window, so "Soon" and "Hand off" come before the conversation is compacted, not after
let compactAt: number | null = null
async function readCompactAt($: EngineInterface) {
  try {
    // 'summary' estimates locally and sends no request
    const b = (await $.session.usage({ breakdown: 'summary' })).context.breakdown
    if (b === undefined) return
    const at = b.isAutoCompactEnabled ? b.autoCompactThreshold : undefined
    compactAt = typeof at === 'number' && at > 0 ? at : null
  } catch {
    // keep the last value read
  }
}

const LIMIT_NAMES: Record<string, string> = { five_hour: '5-hour', seven_day: 'Weekly' }
// Limits always drawn in the same order and position on each service row (keeps the columns aligned)
const SLOT_KINDS = ['five_hour', 'seven_day']

// Claude's limits as the engine reports them. When it reports one of the two fixed windows and not the other,
// the account has no such window (a plan with a weekly limit only): mark it, so it is drawn as 'none' and not as unknown.
// With neither reported (for example a gateway's spend limit only) nothing is known about them, and nothing is marked
const claudeLimits = (rl: UsageReading['rateLimits']): Limit[] => {
  const got: Limit[] = rl.map(r => ({ kind: r.kind, percentUsed: r.percentUsed, resetsAt: r.resetsAt ?? null }))
  if (!got.some(l => SLOT_KINDS.includes(l.kind))) return got
  const missing = SLOT_KINDS.filter(kind => !got.some(l => l.kind === kind))
  return [...got, ...missing.map(kind => ({ kind, percentUsed: 0, resetsAt: null, none: true }))]
}

const toCtx = (u: UsageReading): Ctx => ({
  percent: u.context.percent ?? null,
  tokens: u.context.tokens ?? null,
  window: u.context.window,
  compactAt,
  limits: claudeLimits(u.rateLimits),
  costUsd: u.cost?.usd ?? null,
})

let refreshing = false
let lastRefresh = 0
let starting = false // repeated presses of Handoff & clear start it only once
// Python used to run the usage script. Remembers the first name that works (for systems with python3 but no python)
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
        continue // no executable by this name
      }
      if (out.exitCode !== 0) continue
      const parsed = JSON.parse(out.stdout.trim()) as Omit<CliUsage, 'at'>
      python = exe
      await update($, usage, () => ({ ...parsed, at: now }))
      break
    }
    lastRefresh = now
  } catch {
    // If usage cannot be read, leave the rest of the band as it is
  } finally {
    refreshing = false
  }
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const result = await next(e)
    // A new conversation always starts idle (so 'Clearing…' does not linger after a clear)
    await update($, phase, () => 'idle' as Phase)
    await update($, isBusy, () => false)
    starting = false
    void refresh($)
    try {
      await readCompactAt($)
      const u = await $.session.usage()
      await update($, ctx, () => toCtx(u))
    } catch {
      // Numbers may be missing before the first reply: session.measure fills them in
    }
    $.clock.every(5 * 60 * 1000, () => void refresh($))
    if ((await $.store.get(RESUME_KEY)) === true) {
      try {
        await $.prompt.fill({ text: `Read the handoff note at the top of ${MEMO} and continue from there.` })
        await $.store.set(RESUME_KEY, false) // cleared only after filling: if filling fails, it is filled again on the next start
      } catch {
        // could not fill the prompt
      }
    }
    return result
  })

  // Redraw the bars when context use or subscription limits change after a reply
  on('session.measure', async ($, e, next) => {
    await readCompactAt($) // the setting or the model may have changed since the last reading
    await update($, ctx, () => toCtx(e))
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    // Never block the user's submission because display state could not be written
    await update($, isBusy, () => true).catch(() => {})
    try {
      return await next(e)
    } catch (err) {
      await update($, isBusy, () => false).catch(() => {}) // do not get stuck on 'Working' if the submission fails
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
      done = nonce !== undefined && text.includes(`<!-- handoff-done ${nonce} -->`) // match the whole comment, so a number that only shares a prefix does not count
    } catch {
      done = false
    }

    if (!done || e.isAborted) {
      await update($, phase, () => 'idle' as Phase)
      $.ui.toast('Did not clear: the handoff note has no completion marker. Please check the note.')
      return result
    }

    await update($, phase, () => 'clearing' as Phase)
    await $.store.set(RESUME_KEY, true)
    $.ui.toast('Handoff note confirmed. Clearing the conversation.')
    $.clock.after(800, async () => {
      // Do not clear if new work started or the state changed in the meantime
      if ((await read($, phase)) !== 'clearing' || (await read($, isBusy))) {
        await $.store.set(RESUME_KEY, false)
        await update($, phase, () => 'idle' as Phase)
        $.ui.toast('Did not clear: new work started in the meantime. The handoff note is saved.')
        return
      }
      $.command.run({ command: 'clear' }).catch(async () => {
        await $.store.set(RESUME_KEY, false)
        await update($, phase, () => 'idle' as Phase)
        $.ui.toast('Could not run /clear. The handoff note is saved, so please type /clear yourself.')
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
          $.ui.toast('Please press this after the current work finishes.')
          return
        }
        const nonce = `${await $.clock.now()}`
        await $.store.set(NONCE_KEY, nonce)
        await update($, phase, () => 'writing' as Phase)
        try {
          await $.prompt.submit({ text: handoffPrompt(nonce) })
        } catch {
          await update($, phase, () => 'idle' as Phase)
          $.ui.toast('Could not send the handoff request. Please press it again.')
        }
      } finally {
        starting = false
      }
    }

    // Row 1: Handoff · bar · % · tokens · verdict (right after the bar) ……… button
    // Rows 2+: one row per service, showing only 5-hour and weekly limit bars (today's token counts were dropped in 0.2.1; the bars are the source of truth for limits)
    // Bars are thin rounded SVGs where graphics are available, colored cells in the terminal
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
        // Thin notches inside the bar at 25%, 50% and 75% (the bar reads as four segments)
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

    // A window the service does not have: a dashed empty bar of the same size (dim dots in the terminal)
    const mkNoBar = (px: number, cells: number, alt: string) =>
      Svg !== undefined ? (
        <Svg
          source={
            `<svg xmlns="http://www.w3.org/2000/svg" width="${px}" height="10" viewBox="0 0 ${px} 10">` +
            `<rect x="0.5" y="2.5" width="${px - 1}" height="5" rx="2.5" fill="none" stroke="#888" stroke-opacity="0.55" stroke-dasharray="3 3"/>` +
            '</svg>'
          }
          alt={alt}
          width={px}
          height={10}
        />
      ) : (
        <Box width={cells} height={1}>
          <Text dimColor>{'·'.repeat(cells)}</Text>
        </Box>
      )

    // Measure against the auto-compaction point when it is below the model's window, otherwise against the window
    const at = c?.compactAt ?? null
    const base = c ? (at !== null && at < c.window ? at : c.window) : null
    const pct =
      c && c.tokens !== null && base !== null && base > 0
        ? Math.min(100, Math.round((c.tokens / base) * 100))
        : (c?.percent ?? null)
    const level = pct === null ? 'none' : pct >= URGENT ? 'urgent' : pct >= CAUTION ? 'caution' : 'ok'
    const ctxTone: Tone = pct === null ? 'normal' : toneOf(pct, CAUTION, URGENT)
    const alertColor = themeOf(ctxTone)
    // Band width in cells. Where it is unknown, use one row and 30 cells
    const cols = typeof e.props.bodyColumns === 'number' && e.props.bodyColumns > 0 ? e.props.bodyColumns : null
    const narrow = cols !== null && cols < (Svg !== undefined ? NARROW_GUI : NARROW_TERM)
    const tight = cols !== null && cols < TIGHT
    const barCells =
      cols === null
        ? BAR_CELLS
        : Math.max(MIN_BAR_CELLS, Math.min(BAR_CELLS, cols - ROW1_TEXT_CELLS - (narrow ? 0 : ACTION_CELLS)))
    const verdict = level === 'urgent' ? 'Hand off' : level === 'caution' ? 'Soon' : level === 'ok' ? 'OK' : ''

    const action =
      p === 'writing' ? (
        <Text size="footnote" dimColor>Writing and checking handoff note…</Text>
      ) : p === 'clearing' ? (
        <Text size="footnote" dimColor>Clearing…</Text>
      ) : busy ? (
        <Text size="footnote" dimColor>Working</Text>
      ) : (
        <Button
          key="handoff"
          label="Handoff & clear"
          variant={level === 'urgent' ? 'primary' : 'secondary'}
          onPress={start}
        >
          <Text size="footnote">Handoff & clear</Text>
        </Button>
      )

    // Time until reset: "3h 36m", "3d 17h"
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

    // One service row: [name] [5-hour bar % time left · Weekly bar % time left · extra]. No row when there is nothing to show
    // 5-hour and Weekly keep fixed positions on every row: a value not read keeps its slot ('–'), a window the service does not have is drawn as a dashed empty bar and 'none', and the % and time-left cells have fixed widths
    // A limit past its reset time is drawn as 0% instead of the old value. When space runs out, a whole group wraps to the next line (leaving the name column blank)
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
              const absent = l !== null && l.none === true
              const expired = l !== null && l.resetsAt !== null && Date.parse(l.resetsAt) <= now
              const used = l === null || absent ? null : expired ? 0 : l.percentUsed
              const t = toneOf(used ?? 0, 60, 85)
              const name = LIMIT_NAMES[kind] ?? kind
              const rest = l === null || absent || expired ? '' : left(l.resetsAt)
              const alt = absent
                ? `${label} has no ${name} limit`
                : used === null
                  ? `${label} ${name} limit unknown`
                  : `${label} ${name} limit ${used}% used`
              return (
                <Box key={kind} alignItems="center" columnGap="sm" flexShrink={0}>
                  <Box minWidth={6} flexShrink={0}>
                    <Text dimColor size="caption">
                      {name}
                    </Text>
                  </Box>
                  {absent ? mkNoBar(100, 10, alt) : mkBar(used ?? 0, 100, 10, t, alt)}
                  <Box minWidth={4} flexShrink={0} justifyContent="flex-end">
                    <Text size="footnote" weight="semibold" tabular color={themeOf(t)} dimColor={used === null}>
                      {absent ? 'none' : used === null ? '–' : `${Math.round(used)}%`}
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

    // 'Terminal today' shows only for values read today (so yesterday's value is not shown as today's if refreshes keep failing after midnight)
    const sameDay = u !== null && new Date(u.at).toDateString() === new Date(now).toDateString()
    const claudeRow = serviceRow('Claude', limits, sameDay && hasSpend(u?.claude) ? `Terminal today ${fmt(u?.claude ?? null)}` : '')
    const gptRow = serviceRow('GPT', u?.codex?.limits ?? [], '')
    const geminiRow = serviceRow('Gemini', u?.gemini?.limits ?? [], '')
    const divider =
      claudeRow === null && gptRow === null && geminiRow === null ? null : Svg !== undefined ? (
        <Svg
          source={
            '<svg xmlns="http://www.w3.org/2000/svg" width="3000" height="1" viewBox="0 0 3000 1" preserveAspectRatio="none">' +
            '<rect width="3000" height="1" fill="#888" fill-opacity="0.45"/></svg>'
          }
          alt="Divider"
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
                <Text size="footnote">Handoff</Text>
              </Box>
              {mkBar(pct ?? 0, 300, barCells, ctxTone, `Context ${pct ?? 0}% used`, true)}
              <Box flexShrink={0}>
                <Text size="footnote" weight="semibold" tabular color={alertColor}>
                  {pct === null ? '--%' : `${pct}%`}
                </Text>
              </Box>
            </Box>
            <Box alignItems="center" columnGap="md" flexShrink={0}>
              {c && c.tokens !== null ? (
                <Text size="footnote" dimColor tabular>
                  {fmtTokens(c.tokens)} / {fmtTokens(base ?? c.window)}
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
