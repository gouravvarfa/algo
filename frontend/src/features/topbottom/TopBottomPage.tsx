import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ApiError, get, post, put } from '../../lib/api'
import { useToast } from '../../lib/toast'
import { useDataSource } from '../../lib/datasource'
import { dt, money, n2, num, sign, words } from '../../lib/format'
import { perQtyUnit, pnlUnits, unitsLabel } from '../../lib/pnl'
import { fresh, streamSpec, useLiveTicks } from '../../lib/stream'
import type { IndexQuote, JournalEvent, Overview, Position, Snapshot, Trade } from '../../lib/types'
import { KEEP } from '../../lib/warm'
import { futuresOf, pickInstrument } from './pick'
import { RealSwitch } from './RealSwitch'
import { TradeChart } from './TradeChart'

type Candle15 = { time: number; open: number; high: number; low: number; close: number }
import './topbottom.css'

const SINCE = '2026-01-01T00:00:00+05:30'      // history starts on 1 Jan 2026

/** Is the market of this instrument open: MCX for gold / silver futures (open until late evening), NSE for the rest. */
function sessionOpen(ov: { market_open?: boolean; mcx_open?: boolean } | undefined, inst: { exch_seg?: string } | undefined): boolean {
  return !!(inst?.exch_seg === 'MCX' ? ov?.mcx_open : ov?.market_open)
}

function useInstrumentId(only?: string[]) {
  const ds = useDataSource()
  const qc = useQueryClient()
  const ov = useQuery({
    queryKey: ['tb', ds.key, 'overview'],
    queryFn: ds.overview,
    // closed: asked every 15 s (it was 60 s), so the page turns live within seconds of the open (MCX 09:00, NSE 09:15), not up to a minute late
    // closed: also ask on the whole minute, when every session opens, so the page turns live at 09:00:00 (it was 09:00:09, 16 Nov 2026)
    refetchInterval: (q) => (q.state.data?.market_open || q.state.data?.mcx_open ? 10_000 : Math.min(15_000, 60_000 - (Date.now() % 60_000) + 300)),
    gcTime: KEEP,                                    // kept 30 minutes: coming back to the page shows it at once (lib/warm.ts fetches it ahead)
  })
  const [params] = useSearchParams()
  const futures = futuresOf(ov.data, only)           // the Real Trades page: only instruments with real money on them
  const bank = futures.find((i) => i.instrument.symbol === 'BANKNIFTY')
  // the symbol picked in the tabs; the person's own BankNifty is always created on first visit, other symbols exist only if an admin assigned them
  const found = pickInstrument(futures, params.get('s'), only)
  const add = useMutation({
    mutationFn: () => post('/api/instruments', { symbol: 'BANKNIFTY', instrument_type: 'FUTURE', timeframe: '1D', size: 1, lookback_days: Math.ceil((Date.now() - new Date(SINCE).getTime()) / 864e5) }),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ['tb', ds.key, 'overview'] }) },
  })
  // a person's own page adds the BankNifty futures strategy the first time it is opened; an admin looking at someone else never creates anything
  const needsAdd = !only && ov.isSuccess && !bank && !ds.readOnly && futures.length === 0
  return { ov, found, add, needsAdd, futures }
}

/** `realOnly`: the Real Trades page. The same dashboard, but only the instruments in `only` (real money on them) and only real fills; `top` / `bottom` are
 * shown above the tabs and below the dashboard (the all-instruments totals and the list of every real trade). */
export default function TopBottomPage({ realOnly = false, only, top, bottom }: { realOnly?: boolean; only?: string[]; top?: ReactNode; bottom?: ReactNode } = {}) {
  const ds = useDataSource()
  const qc = useQueryClient()
  const { ov, found, add, needsAdd, futures } = useInstrumentId(realOnly ? only ?? [] : only)   // Auto Stocks: the same dashboard, only its paper auto stocks
  const [, setParams] = useSearchParams()
  const [tf, setTf] = useState<'1D' | '15m'>(() => { try { return localStorage.getItem('dash.tf') === '15m' ? '15m' : '1D' } catch { return '1D' } })
  const pickTf = (v: '1D' | '15m') => { setTf(v); try { localStorage.setItem('dash.tf', v) } catch { /* private window */ } }
  const [kind, setKind] = useState<'line' | 'candle'>(() => { try { return localStorage.getItem('dash.ctype') === 'candle' ? 'candle' : 'line' } catch { return 'line' } })
  const [fit, setFit] = useState(0)
  const [showAll, setShowAll] = useState(false)

  if (needsAdd && !add.isPending && !add.isError && !add.isSuccess) add.mutate()

  const snapId = found?.instrument.id
  // 15-minute chart candles (display only), asked only while that view is chosen; a viewing admin's page keeps the daily chart
  const c15 = useQuery({ queryKey: ['tb', 'c15', snapId], queryFn: () => get<{ contract: string; candles: Candle15[] }>(`/api/instruments/${snapId}/candles?minutes=15&days=10`),
    enabled: tf === '15m' && !!snapId && !ds.readOnly, refetchInterval: 30_000, retry: false, gcTime: KEEP })
  const snapQ = useQuery({
    queryKey: ['tb', ds.key, 'snap', found?.instrument.id],
    enabled: !!found,
    queryFn: () => ds.instrument(found!.instrument.id),
    refetchInterval: (q) => (!q.state.data ? 3000 : sessionOpen(ov.data, q.state.data.instrument) ? (q.state.data.feed?.live ? 2000 : 15_000) : 15_000),   // nothing on screen yet: ask again soon
    placeholderData: (prev) => prev,
    gcTime: KEEP,
  })
  const idx = useQuery({ queryKey: ['index', 'BANKNIFTY'], queryFn: () => get<IndexQuote>('/api/index/BANKNIFTY'), refetchInterval: 2000, retry: false })
  const jq = useQuery({ queryKey: ['tb', ds.key, 'journal'], queryFn: () => ds.journal(300), refetchInterval: 30_000, gcTime: KEEP })
  const snap = snapQ.data
  const refresh = useMutation({ mutationFn: () => post('/api/refresh'), onSuccess: () => { void qc.invalidateQueries({ queryKey: ['tb', ds.key] }) } })

  const setKindSaved = (k: 'line' | 'candle') => { setKind(k); try { localStorage.setItem('dash.ctype', k) } catch { /* ignore */ } }

  if (ov.isError && !ov.data) return <div className="page"><div className="alert">Could not load: {(ov.error as Error).message}</div></div>
  if (realOnly && ov.isSuccess && !found) return <div className="page">{top}{bottom}</div>
  if (ds.readOnly && ov.isSuccess && !found) return <div className="page"><div className="card"><h2>No strategy yet</h2><p className="sub" style={{ marginTop: 6 }}>This user has not opened Top Bottom yet, so no strategy is running for them.</p></div></div>
  if (!snap) return <div className="page"><div className="skeleton" style={{ height: 120 }} /><div className="skeleton" style={{ height: 420 }} />{(add.isError || snapQ.isError) && <div className="alert">Could not load the strategy: {((add.error ?? snapQ.error) as Error)?.message}. Retrying.</div>}</div>

  const tabs = futures.length > 1 ? <div className="symtabs" role="tablist">{futures.map((f) => <button key={f.instrument.id} role="tab" aria-selected={f.instrument.id === found?.instrument.id} className={f.instrument.id === found?.instrument.id ? 'on' : ''} onClick={() => setParams({ s: f.instrument.symbol })}
    onMouseEnter={() => void qc.prefetchQuery({ queryKey: ['tb', ds.key, 'snap', f.instrument.id], queryFn: () => ds.instrument(f.instrument.id), staleTime: 2_000, gcTime: KEEP })}
    onTouchStart={() => void qc.prefetchQuery({ queryKey: ['tb', ds.key, 'snap', f.instrument.id], queryFn: () => ds.instrument(f.instrument.id), staleTime: 2_000, gcTime: KEEP })}>{f.instrument.symbol}</button>)}</div> : null
  return <Content tabs={tabs} snap={snap} ov={ov.data!} idx={idx.data} journal={jq.data} kind={kind} setKind={setKindSaved} tf={tf} pickTf={pickTf} c15={c15.data} fit={fit} onFit={() => setFit((f) => f + 1)}
    showAll={showAll} onToggleAll={() => setShowAll((s) => !s)} onRefresh={() => refresh.mutate()} refreshing={refresh.isPending} readOnly={ds.readOnly} updated={snapQ.dataUpdatedAt}
    realOnly={realOnly} top={top} bottom={bottom} />
}

/** Where the price sits between the stop and the entry: how much room is left before the stop is hit. */
const INDEX_STREAM: Record<string, { spec: string; token: string }> = { BANKNIFTY: { spec: 'NSE:99926009', token: '99926009' }, NIFTY: { spec: 'NSE:99926000', token: '99926000' } }
const r2 = (x: number) => Math.round(x * 100) / 100
/** The open position valued at a live price pushed by the stream, with the server's own multiplier (pnlUnits: points x quantity, or lots x point value for
 * MCX gold / silver, which are quoted per 10 g / per kg). The entry, stop and direction are the engine's. */
interface RealTrade { direction: 'BUY' | 'SELL'; qty: number; contract: string; entry_price: number | null; entry_at: number; exit_price: number | null; exit_at: number | null; exit_by: string | null; pnl_points: number | null; pnl_amount: number | null; status: string }
interface RealData { trades: RealTrade[]; real_on: boolean; since: number | null; state: { position: { side: 'BUY' | 'SELL'; qty: number; contract: string; entry_price: number | null } | null; stop_target: number | null; events?: { at: string; text: string }[]; stop_resting?: boolean; stop_watch_pct?: number | null } | null }
const NO_REAL: RealData = { trades: [], real_on: false, since: null, state: null }
// IST wall time like the strategy's own dates ('2026-11-16 10:23'); toISOString() is UTC, which showed 04:53 for a 10:23 fill (17 Nov 2026)
export const iso = (t: number) => new Date((t + 19800) * 1000).toISOString().slice(0, 16).replace('T', ' ')

/** The same page, but with the person's REAL trades: only fills Angel One confirmed. Candles and System Points stay the strategy's. */
export function realSnap(s: Snapshot, d: RealData): Snapshot {
  const rp = d.state?.position
  const open = d.trades.find((t) => t.status === 'OPEN')
  let position: Position | null = null
  const perPoint = rp ? rp.qty * perQtyUnit(s.instrument) : undefined          // the REAL quantity, at the contract's own rupees per point
  if (rp && rp.entry_price != null) {
    const stop = d.state?.stop_target ?? rp.entry_price
    position = livePosition({ direction: rp.side, entry_price: rp.entry_price, entry_date: open ? iso(open.entry_at) : '', active_stop: stop, initial_sl: stop, breakeven: false, gap_state: null, protective_sl: null, pnl_amount: 0, pnl_points: 0, pnl_pct: 0 }, s.ltp, perPoint ?? rp.qty)
  }
  const bar = (t: number) => { let b = s.candles[0]?.time ?? t; for (const k of s.candles) { if (k.time <= t) b = k.time; else break } return b }
  const trades = d.trades.map((t, i) => ({ n: d.trades.length - i, direction: t.direction, status: t.status, live: true, entry_date: iso(t.entry_at), entry_price: t.entry_price ?? 0, active_stop: t.status === 'OPEN' ? (d.state?.stop_target ?? 0) : 0,
    initial_sl: 0, exit_date: t.exit_at ? iso(t.exit_at) : null, exit_price: t.exit_price, exit_reason: t.exit_by ? `${t.exit_by.toUpperCase()}_ORDER` : null, pnl_points: t.pnl_points, pnl_amount: t.pnl_amount,
    pnl_pct: t.pnl_points != null && t.entry_price ? r2(t.pnl_points / t.entry_price * 100) : null, breakeven: false, gap_state: null, contract: t.contract })) as Trade[]
  const markers = d.trades.flatMap((t) => [
    { time: bar(t.entry_at), position: (t.direction === 'BUY' ? 'belowBar' : 'aboveBar') as 'belowBar' | 'aboveBar', shape: t.direction === 'BUY' ? 'arrowUp' : 'arrowDown', color: t.direction === 'BUY' ? '#16a34a' : '#dc2626', text: `${t.direction} ${num(t.entry_price)}` },
    ...(t.exit_at ? [{ time: bar(t.exit_at), position: 'inBar' as const, shape: 'circle', color: '#6b7280', text: `${t.direction === 'BUY' ? 'SELL' : 'BUY'} exit ${num(t.exit_price)}` }] : []),
  ])
  const closed = trades.filter((t) => t.status !== 'OPEN')
  const net = closed.reduce((a, t) => a + (t.pnl_amount ?? 0), 0)
  const wins = closed.filter((t) => (t.pnl_amount ?? 0) > 0).length
  return { ...s, position, trades, markers, waiting: !position, pnl_per_point: perPoint,
    stats: { ...s.stats, live_realized: r2(net), live_trades: closed.length, live_win_rate: closed.length ? r2(wins / closed.length * 100) : null, replay_trades: 0, replay_realized: 0 } }
}

/** Where the real stop is: resting at Angel One, or watched (its order goes out at the same trigger when the price comes within N%). The line on the
 * chart is always the strategy's own stop. */
export function realStopNote(d: RealData | undefined, open: boolean): string {
  if (!open || !d?.state) return ''
  if (d.state.stop_resting) return 'stop order at Angel One'
  if (d.state.stop_watch_pct != null) return `watched: the order goes to Angel One within ${d.state.stop_watch_pct}%`
  return 'stop order not at Angel One yet'
}

/** The chart on 15-minute candles: the same snapshot, its candles replaced, and the entry / exit arrows moved onto the 15-minute candle they fell in. */
export function with15m(s: Snapshot, candles: Candle15[], exch?: string): Snapshot {
  const open = exch === 'MCX' ? 9 * 60 : 9 * 60 + 15
  const first = candles[0]?.time ?? 0
  const bucket = (iso: string | null | undefined): number | null => {
    if (!iso || iso.length < 16) return null
    const t = Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10), +iso.slice(11, 13), +iso.slice(14, 16)) / 1000
    const m = Math.floor((t % 86400) / 60)
    if (m < open) return null
    return t - (m - open) % 15 * 60
  }
  const marks: Snapshot['markers'] = []
  for (const t of s.trades) {
    const a = bucket(t.entry_date)
    if (a != null && a >= first) marks.push({ time: a, position: t.direction === 'BUY' ? 'belowBar' : 'aboveBar', shape: t.direction === 'BUY' ? 'arrowUp' : 'arrowDown', color: t.direction === 'BUY' ? '#16a34a' : '#dc2626', text: `${t.direction} ${num(t.entry_price)}` } as Snapshot['markers'][number])
    const b = bucket(t.exit_date)
    if (b != null && b >= first && t.exit_price != null) marks.push({ time: b, position: 'inBar', shape: 'circle', color: '#64748b', text: `exit ${num(t.exit_price)}` } as Snapshot['markers'][number])
  }
  marks.sort((x, y) => x.time - y.time)
  return { ...s, candles, markers: marks }
}

/** `perPoint`: rupees for a 1.00 move of this position (pnlUnits for the paper position, the real quantity's own for the Real view). */
export function livePosition(p: Position, ltp: number, perPoint: number): Position {
  const pts = p.direction === 'BUY' ? ltp - p.entry_price : p.entry_price - ltp
  return { ...p, pnl_points: r2(pts), pnl_amount: r2(pts * perPoint), pnl_pct: r2((pts / p.entry_price) * 100) }
}

function StopBar({ dir, entry, stop, ltp }: { dir: string; entry: number; stop: number; ltp: number }) {
  const room = dir === 'BUY' ? ltp - stop : stop - ltp
  const lo = Math.min(entry, stop, ltp), hi = Math.max(entry, stop, ltp), w = hi - lo || 1
  const at = (v: number) => `${((v - lo) / w) * 100}%`
  return (
    <div className="stopbar">
      <div className="track"><i className="stop" style={{ left: at(stop) }} /><i className="entry" style={{ left: at(entry) }} /><i className="ltp" style={{ left: at(ltp) }} /></div>
      <div className="legend2"><span><i className="stop" />stop {num(stop)}{stop === entry ? ' (= entry)' : ''}</span>{stop !== entry && <span><i className="entry" />entry {num(entry)}</span>}<span><i className="ltp" />now {num(ltp)}</span><span className="spacer" /><b className={room >= 0 ? 'pos' : 'neg'}>{num(room)} pts room to stop</b></div>
    </div>
  )
}

interface CP {
  tabs?: ReactNode
  snap: Snapshot; ov: Overview; idx?: IndexQuote; journal?: JournalEvent[]; kind: 'line' | 'candle'; setKind: (k: 'line' | 'candle') => void; tf: '1D' | '15m'; pickTf: (v: '1D' | '15m') => void; c15?: { contract: string; candles: Candle15[] }; fit: number; onFit: () => void
  showAll: boolean; onToggleAll: () => void; onRefresh: () => void; refreshing: boolean; readOnly: boolean; updated: number
  realOnly?: boolean; top?: ReactNode; bottom?: ReactNode
}

/** Switch the Top-Bottom strategy off or on for this account. Off = nothing new is evaluated (no signals, entries or exits); an admin's switch-off can only be undone by an admin. */
function StrategySwitch() {
  const qc = useQueryClient()
  const toast = useToast()
  const q = useQuery({ queryKey: ['me', 'strategy'], queryFn: () => get<{ enabled: boolean; locked: boolean }>('/api/me/strategy'), refetchInterval: 30_000 })
  const set = useMutation({
    mutationFn: (enabled: boolean) => post<{ enabled: boolean; locked: boolean }>('/api/me/strategy', { enabled }),
    onSuccess: (d) => { toast(d.enabled ? 'Strategy is ON' : 'Strategy is OFF'); void qc.invalidateQueries({ queryKey: ['me', 'strategy'] }) },
    onError: (e) => toast(e instanceof ApiError ? e.message : 'Could not change the strategy'),
  })
  const on = q.data?.enabled !== false
  return (
    <div className="stratswitch" title={q.data?.locked ? 'An admin switched this off; only an admin can switch it back on.' : 'Switch the strategy off to stop new signals, entries and exits.'}>
      <span className="k">Strategy</span>
      <button className={'toggle' + (on ? ' on' : '')} role="switch" aria-checked={on} aria-label="Top-Bottom strategy on or off" disabled={set.isPending || (!on && !!q.data?.locked)}
        onClick={() => { if (on && !confirm('Switch the strategy OFF? Nothing new will be evaluated: no signals, entries or exits (the open position is not closed).')) return; set.mutate(!on) }}><i /></button>
      <b className={on ? 'pos' : 'neg'}>{on ? 'ON' : q.data?.locked ? 'OFF · locked by admin' : 'OFF'}</b>
    </div>
  )
}

/** 'BUY + SELL' (the strategy as it always was) or 'Only BUY': a SELL signal then only closes the BUY and no short is taken (owner, 7 Dec 2026). Per strategy. */
function DirectionPick({ id, longOnly }: { id: string; longOnly: boolean }) {
  const qc = useQueryClient()
  const toast = useToast()
  const set = useMutation({
    mutationFn: (v: boolean) => put<{ long_only: boolean }>(`/api/instruments/${id}/direction`, { long_only: v }),
    onSuccess: (d) => { toast(d.long_only ? 'Only BUY: a SELL signal now only closes the BUY' : 'BUY + SELL: the strategy takes both sides again'); void qc.invalidateQueries({ queryKey: ['tb'] }) },
    onError: (e) => toast(e instanceof ApiError ? e.message : 'Could not change it'),
  })
  const pick = (v: boolean) => {
    if (v === longOnly || set.isPending) return
    if (!confirm(v ? 'Only BUY: SELL signals will only close the BUY position; no short entry is taken (paper and real). The paper history is worked out again this way. Continue?'
      : 'BUY + SELL: the strategy takes SELL (short) entries again (paper and real). Continue?')) return
    set.mutate(v)
  }
  return (
    <div className="stratswitch" title="BUY + SELL: the strategy reverses into a short on a SELL signal. Only BUY: a SELL signal only closes the BUY and the account stays flat until the next BUY.">
      <span className="k">Trades</span>
      <div className="symtabs" role="radiogroup" aria-label="Which side the strategy trades">
        <button role="radio" aria-checked={!longOnly} className={!longOnly ? 'on' : ''} disabled={set.isPending} onClick={() => pick(false)}>BUY + SELL</button>
        <button role="radio" aria-checked={longOnly} className={longOnly ? 'on' : ''} disabled={set.isPending} onClick={() => pick(true)}>Only BUY</button>
      </div>
    </div>
  )
}

function StrategyOffBanner() {
  const q = useQuery({ queryKey: ['me', 'strategy'], queryFn: () => get<{ enabled: boolean; locked: boolean }>('/api/me/strategy'), refetchInterval: 30_000 })
  if (q.data?.enabled !== false) return null
  return <div className="banner warn" role="status"><span><b>Strategy is OFF.</b> {q.data.locked ? 'An admin switched it off; only an admin can switch it back on. ' : ''}Nothing new is evaluated: no signals, entries or exits. An open position is not closed.</span></div>
}

function Content({ tabs, snap: s0, ov, idx, journal, kind, setKind, tf, pickTf, c15, fit, onFit, showAll, onToggleAll, onRefresh, refreshing, readOnly, updated, realOnly = false, top, bottom }: CP) {
  const rq = useQuery({ queryKey: ['broker-tb-trades', s0.instrument.id], queryFn: () => get<RealData>(`/api/me/broker/tb/${s0.instrument.id}/trades`), enabled: !readOnly, refetchInterval: 10_000, retry: false })
  const [pick, setPick] = useState<'paper' | 'real' | null>(null)
  const hasReal = !!rq.data && (rq.data.real_on || rq.data.trades.length > 0 || !!rq.data.state?.position)
  // the Real Trades page is always the real view (never a paper number, even before the real data has loaded)
  const view = realOnly ? 'real' : hasReal ? (pick ?? (rq.data!.real_on || rq.data!.state?.position ? 'real' : 'paper')) : 'paper'
  const s = useMemo(() => (view === 'real' ? realSnap(s0, rq.data ?? NO_REAL) : s0), [view, rq.data, s0])
  const st = s.stats, inst = s.instrument
  // the chart's snapshot is made once per new data, not on every pushed tick: a new object each render set the whole chart again about
  // 8 times a second in the 15-minute view (and took its newest candle back to the 30-second-old poll between ticks)
  const on15 = tf === '15m' && !!c15?.candles?.length
  const chartSnap = useMemo(() => (on15 && c15 ? with15m(s, c15.candles, inst.exch_seg) : s), [on15, c15, s, inst.exch_seg])
  // live prices pushed by the server (SSE): the futures contract being traded and its index; the engine's own numbers (entry, stop, signals) are unchanged
  const ix = INDEX_STREAM[inst.symbol]
  const open = sessionOpen(ov, inst)        // MCX (gold, silver) stays live in the evening after NSE closes: before, its ticks stopped at 15:30
  const { ticks } = useLiveTicks([streamSpec(inst.exch_seg, inst.token), ix?.spec], open)
  const futTick = inst.token ? ticks[inst.token] : undefined
  const liveLtp = fresh(futTick) ? futTick.ltp : undefined
  const ltp = liveLtp ?? s.ltp
  const p = s.position && liveLtp != null ? livePosition(s.position, liveLtp, s.pnl_per_point ?? pnlUnits(inst)) : s.position
  const ixTick = ix ? ticks[ix.token] : undefined
  const ixLive = fresh(ixTick) ? ixTick.ltp : undefined
  const be = (s as { rules?: { breakeven_pct?: number } }).rules?.breakeven_pct ?? 2
  const closed = useMemo(() => s.trades.filter((t) => t.status !== 'OPEN'), [s.trades])
  const wins = closed.filter((t) => (t.pnl_amount ?? 0) > 0)
  const pts = closed.reduce((a, t) => a + (t.pnl_points ?? 0), 0)
  const net = closed.reduce((a, t) => a + (t.pnl_amount ?? 0), 0)
  const rows = showAll ? s.trades : s.trades.slice(0, 8)
  const f = s.feed
  const live = open ? (liveLtp != null ? 'LIVE · pushed ticks' : f?.live ? `LIVE · ticks (${f.age_s != null ? f.age_s.toFixed(1) : '–'} s)` : 'LIVE · polling (tick feed down)') : 'Market closed · last close'
  const up = (idx?.change ?? 0) >= 0
  const lastRoll = s.rolls?.length ? s.rolls[s.rolls.length - 1] : null

  return (
    <div className="page tbpage">
      {top}
      {tabs}
      <StrategyOffBanner />
      <section className={`tbhero ${p ? (p.pnl_amount >= 0 ? 'up' : 'down') : ''}`}>
        <div className="hero-main">
          <div className="hero-top">
            <span className="eyebrow">Top-Bottom strategy · {inst.symbol} futures · daily</span>
            {view === 'real' && <span className="chip bad" title="Only orders Angel One filled for you">REAL money</span>}
            {hasReal && !realOnly && <span className="seg" title="Paper: the strategy's own trades. Real: only your Angel One fills since you turned real on.">
              <button className={view === 'paper' ? 'on' : ''} onClick={() => setPick('paper')}>Paper</button>
              <button className={view === 'real' ? 'on' : ''} onClick={() => setPick('real')} style={view === 'real' ? { background: 'var(--danger)', color: '#fff' } : undefined}>Real</button>
            </span>}
            <span className={'livepill' + (open ? ' on' : '')}><i />{live}</span>
          </div>
          <div className="hero-pos">
            {p ? <span className={`dirpill ${p.direction === 'BUY' ? 'buy' : 'sell'}`}>{p.direction === 'BUY' ? '▲' : '▼'} {p.direction}</span> : <span className="dirpill flat">FLAT</span>}
            <span className="hero-sym">{inst.trading_symbol}</span>
            <span className="sub">{inst.lots || 1} lot · qty {inst.quantity}{inst.point_value ? ` · ${unitsLabel(inst)}` : ''} · exp {inst.expiry}</span>
          </div>
          <RealSwitch instrumentId={inst.id} symbol={inst.symbol} />
          <div className="hero-pnl">
            <span className="k">Open P&amp;L</span>
            <b className={`num ${sign(p?.pnl_amount)}`}>{p ? money(p.pnl_amount) : '–'}</b>
            {p && <span className={`trend ${sign(p.pnl_amount)}`}>{p.pnl_amount >= 0 ? '+' : ''}{num(p.pnl_points)} pts · {p.pnl_pct}%</span>}
          </div>
          {p ? <StopBar dir={p.direction} entry={p.entry_price} stop={p.active_stop} ltp={ltp} /> : <p className="sub">{view === 'real' ? 'No real position. The first real order goes out at the next new System Point.' : s.waiting ? 'Waiting for a new System Point.' : 'No open position.'}</p>}
        </div>
        <div className="hero-side">
          <div className="hero-q"><span className="k">{inst.symbol} fut</span><b className="num">{num(ltp)}</b></div>
          {idx?.price != null && inst.symbol === 'BANKNIFTY' && <div className="hero-q" title={`previous close ${num(idx.prev_close)} · source: ${idx.source}`}><span className="k">BankNifty index</span><b className="num">{num(ixLive ?? idx.price)}</b>{idx.change != null && <span className={`num ${up ? 'pos' : 'neg'}`}>{up ? '+' : '−'}{num(Math.abs(idx.change))} ({up ? '+' : '−'}{Math.abs(idx.pct ?? 0).toFixed(2)}%)</span>}</div>}
          <div className="hero-q"><span className="k">Updated</span><span className="num">{updated ? new Date(updated).toLocaleTimeString() : '–'}</span></div>
          {!readOnly && <StrategySwitch />}
          {!readOnly && <DirectionPick id={inst.id} longOnly={!!inst.long_only} />}
          {!readOnly && <button className="btn sm" onClick={onRefresh} disabled={refreshing}>{refreshing ? 'Refreshing…' : 'Refresh'}</button>}
        </div>
      </section>

      <div className="tbkpis">
        <div className="stat"><div className="k">Entry</div><div className="v">{p ? num(p.entry_price) : '–'}</div><div className="s">{p ? dt(p.entry_date) : 'no open position'}</div></div>
        <div className="stat"><div className="k">Active stop</div><div className="v">{p ? num(p.active_stop) : '–'}</div><div className="s">{view === 'real' ? realStopNote(rq.data, !!p) : p ? (p.breakeven ? `breakeven SL (${be}% done)` : 'structural / trailing') : ''}</div></div>
        <div className="stat"><div className="k">Latest top</div><div className="v">{n2(s.latest_top)}</div><div className="s">confirmed swing</div></div>
        <div className="stat"><div className="k">Latest bottom</div><div className="v">{n2(s.latest_bottom)}</div><div className="s">confirmed swing</div></div>
        <div className="stat"><div className="k">Closed trades · win</div><div className="v">{closed.length} · {closed.length ? `${(wins.length / closed.length * 100).toFixed(0)}%` : '–'}</div><div className="s">all closed trades</div></div>
        <div className="stat"><div className="k">Net P&amp;L (closed)</div><div className={`v ${sign(net)}`}>{money(net)}</div><div className="s">{num(pts)} pts</div></div>
      </div>

      <div className="tbgrid">
        <div className="card chartcard">
          <div className="card-head">
            <h2>{inst.trading_symbol} · {tf === '15m' ? '15 min' : inst.timeframe} · qty {inst.quantity}</h2>

            <span className="spacer" />
            <span className="seg"><button className={tf === '1D' ? 'on' : ''} onClick={() => pickTf('1D')}>1D</button><button className={tf === '15m' ? 'on' : ''} onClick={() => pickTf('15m')}>15m</button></span>
            <span className="seg"><button className={kind === 'line' ? 'on' : ''} onClick={() => setKind('line')}>Line</button><button className={kind === 'candle' ? 'on' : ''} onClick={() => setKind('candle')}>Candles</button></span>
            <button className="btn sm" onClick={onFit}>Fit</button>
          </div>
          <span className="legend"><i style={{ background: 'var(--accent)' }} />Close <i className="dash" style={{ color: 'var(--success)' }} />Entry <i className="dash" style={{ color: 'var(--danger)' }} />Stop-loss ▲ BUY ▼ SELL <b style={{ color: 'var(--warning)' }}>●</b> latest TOP / BOTTOM</span>
          {/* Line or Candles, whichever is chosen, also on 15 minutes (owner, 21 Nov 2026: the 15m view was always candles and Line did nothing) */}
          <TradeChart snap={chartSnap} kind={kind} fitSignal={fit} liveLtp={liveLtp} liveTs={liveLtp != null ? futTick?.ts : undefined} step={on15 ? 900 : 86400} />
          {tf === '15m' && <p className="note">15-minute chart of {c15?.contract ?? inst.trading_symbol} for display (from the stored 1-minute candles and live ticks); the strategy itself still uses daily System Points.</p>}
          {s.engine_note && <p className={`note ${s.engine_warning ? 'neg' : ''}`} style={s.engine_warning ? { fontWeight: 650 } : undefined}>{s.engine_warning ? '⚠ ' : '✔ '}{s.engine_note}</p>}
          <p className="note">Last confirmed bar {s.last_confirmed_bar.slice(0, 10)}. The rightmost point is today&apos;s forming candle (Angel One) and can still change; signals use confirmed closes and the 15-minute gap protocol.</p>
        </div>

        <div className="side">
          <div className="card">
            <div className="card-head"><h2>Strategy summary</h2></div>
            <dl className="kv2">
              <dt>Strategy</dt><dd>Top-Bottom</dd>
              <dt>Instrument</dt><dd>{inst.trading_symbol}</dd>
              <dt>Active contract</dt><dd>{inst.trading_symbol} · exp {inst.expiry}</dd>
              {lastRoll && <><dt>Last roll</dt><dd>{dt(lastRoll.time)}<br /><span className="sub">{lastRoll.from} @ {num(lastRoll.old_price)} → {lastRoll.to} @ {num(lastRoll.new_price)}</span></dd></>}
              <dt>Quantity</dt><dd>{inst.lots || 1} lot · {inst.quantity}</dd>
              <dt>State</dt><dd className={p ? (p.direction === 'BUY' ? 'pos' : 'neg') : ''}>{p ? p.direction : s.waiting ? 'Flat · waiting' : 'Flat'}</dd>
              <dt>Entry</dt><dd>{p ? <>{num(p.entry_price)}<br /><span className="sub">{dt(p.entry_date)}</span></> : '–'}</dd>
              <dt>Initial SL</dt><dd>{p ? num(p.initial_sl) : '–'}</dd>
              <dt>Active stop</dt><dd>{p ? num(p.active_stop) : '–'}</dd>
              <dt>{be}% breakeven</dt><dd>{p ? (p.breakeven ? 'reached' : 'not yet') : '–'}</dd>
              <dt>Gap protocol</dt><dd>{p?.gap_state ? words(p.gap_state) : '–'}</dd>
              <dt>Protective SL today</dt><dd>{p?.protective_sl ? num(p.protective_sl) : '–'}</dd>
            </dl>
          </div>
          <div className="card">
            <div className="card-head"><h2>Key stats</h2><span className="chip muted">all closed trades</span></div>
            <dl className="kv2">
              <dt>Closed trades</dt><dd>{closed.length}</dd>
              <dt>Win rate</dt><dd>{closed.length ? `${(wins.length / closed.length * 100).toFixed(1)}%` : '–'}</dd>
              <dt>Net points</dt><dd className={sign(pts)}>{num(pts)}</dd>
              <dt>Net P&amp;L ({unitsLabel(inst)})</dt><dd className={sign(net)}>{money(net)}</dd>
              <dt>Live realized</dt><dd className={sign(st.live_realized)}>{money(st.live_realized)}</dd>
              <dt>Live trades / win</dt><dd>{st.live_trades} / {st.live_win_rate == null ? '–' : `${st.live_win_rate}%`}</dd>
              {view === 'paper' && <><dt>History trades</dt><dd>{st.replay_trades}</dd>
              <dt>History realized</dt><dd className={sign(st.replay_realized)}>{money(st.replay_realized)}</dd></>}
            </dl>
          </div>
        </div>
      </div>

      <div className="card">
        <div className="card-head"><h2>Recent trade legs</h2><span className="spacer" /><button className="btn sm" hidden={s.trades.length <= 8} onClick={onToggleAll}>{showAll ? 'Show recent' : `Show all (${s.trades.length})`}</button></div>
        <div className="scroll"><TradesTable rows={rows} /></div>
        <p className="note">{view === 'real' ? 'REAL trades: only orders Angel One filled for you, since you turned real on. P&L is before brokerage and taxes.' : 'Greyed rows are history from before this instrument was added: not counted in live P&L.'}</p>
      </div>

      {view === 'real' ? (
        <div className="card">
          <div className="card-head"><h2>Real order log</h2><span className="chip bad">REAL</span></div>
          <p className="note" style={{ marginTop: 0, marginBottom: 8 }}>Every step of your real orders for {inst.symbol}: sent, filled, stop moved, cancelled, skipped and why. Paper events are not shown here.</p>
          <div className="scroll" style={{ maxHeight: 360, overflowY: 'auto' }}><RealEventLog events={rq.data?.state?.events} /></div>
        </div>
      ) : (
        <div className="card">
          <div className="card-head"><h2>Live event log</h2></div>
          <p className="note" style={{ marginTop: 0, marginBottom: 8 }}>Every ENTRY, EXIT, stop-to-breakeven and gap-protocol event of the live trades, written the moment the engine first sees it. Rows marked <b>backfill</b> were already in history when the log started.</p>
          <div className="scroll" style={{ maxHeight: 360, overflowY: 'auto' }}><JournalTable events={journal?.filter((e) => !e.symbol || e.symbol === inst.symbol)} /></div>
        </div>
      )}
      {bottom}
    </div>
  )
}

/** The real-order executor's own log for this instrument (newest first): only real-money steps, never a paper event. */
export function RealEventLog({ events }: { events?: { at: string; text: string }[] }) {
  const rows = [...(events ?? [])].reverse()
  return (
    <table>
      <thead><tr><th className="l">Time</th><th className="l">What happened</th></tr></thead>
      <tbody>
        {rows.map((e, i) => <tr key={`${e.at}-${i}`}><td className="l mono">{e.at}</td><td className="l">{e.text}</td></tr>)}
        {!rows.length && <tr><td colSpan={2} className="empty">No real order yet. The first one goes out at the next new System Point after you turned REAL on.</td></tr>}
      </tbody>
    </table>
  )
}

function TradesTable({ rows }: { rows: Trade[] }) {
  return (
    <table>
      <thead><tr><th>#</th><th className="l">Side</th><th className="l">Contract</th><th className="l">Entry time</th><th>Entry</th><th>Stop</th><th className="l">Exit time</th><th>Exit</th><th>Points</th><th>P&amp;L</th><th className="l">Status</th></tr></thead>
      <tbody>
        {rows.map((t) => (
          <tr key={`${t.n}-${t.entry_date}`} className={t.live ? '' : 'replay'}>
            <td className="num">{t.n}</td>
            <td className="l"><span className={`badge ${t.direction}`}>{t.direction}</span></td>
            <td className="l">{(t.contract ?? '').replace(/^[A-Z&-]+?(?=\d{2}[A-Z]{3}\d{2}FUT$)|FUT$/g, '')}{t.rolled_in && <span className="chip muted" style={{ marginLeft: 6 }} title="Continued from the previous contract (at its cutoff, or at the hold limit)">rolled in</span>}</td>
            <td className="l">{dt(t.entry_date)}</td><td className="num">{num(t.entry_price)}</td><td className="num">{num(t.active_stop)}</td>
            <td className="l">{dt(t.exit_date)}</td><td className="num">{num(t.exit_price)}</td>
            <td className={`num ${sign(t.pnl_points)}`}>{num(t.pnl_points)}</td><td className={`num ${sign(t.pnl_amount)}`}>{money(t.pnl_amount)}</td>
            <td className="l">{t.status}{t.breakeven ? ' · 2% → BE' : ''}{t.gap_state ? ` · ${words(t.gap_state)}` : ''}{t.exit_reason ? ` · ${words(t.exit_reason)}` : ''}</td>
          </tr>
        ))}
        {!rows.length && <tr><td colSpan={11} className="empty">No trades yet.</td></tr>}
      </tbody>
    </table>
  )
}

function JournalTable({ events }: { events?: JournalEvent[] }) {
  if (!events) return <div className="skeleton" style={{ height: 120 }} />
  return (
    <table>
      <thead><tr><th className="l">Recorded at</th><th className="l">Event</th><th className="l">Instrument</th><th className="l">Side</th><th>Entry</th><th className="l">Detail</th><th>P&amp;L</th></tr></thead>
      <tbody>
        {events.map((e, i) => (
          <tr key={i}>
            <td className="l">{e.at.replace('T', ' ').slice(0, 19)}{e.backfill && <span className="chip muted" style={{ marginLeft: 6 }}>backfill</span>}</td>
            <td className="l"><span className="chip">{words(e.event)}</span></td>
            <td className="l">{e.trading_symbol ?? e.symbol}</td><td className="l">{e.direction}</td><td className="num">{n2(e.entry_price)}</td>
            <td className="l">{e.event === 'ENTRY' ? `SL ${n2(e.initial_sl)}` : e.event === 'EXIT' ? `${n2(e.exit_price)} · ${words(e.reason)} · ${dt(e.exit_date)}` : e.event === 'GAP' ? `${e.gap_state}${e.protective_sl ? ` · protective SL ${n2(e.protective_sl)}` : ''}` : `stop → ${n2(e.active_stop)}`}</td>
            <td className="num">{e.event === 'EXIT' && e.pnl_amount != null ? <span className={sign(e.pnl_amount)}>₹{n2(e.pnl_amount)}</span> : ''}</td>
          </tr>
        ))}
        {!events.length && <tr><td colSpan={7} className="empty">No live events yet. They appear here as soon as the paper trader enters or exits.</td></tr>}
      </tbody>
    </table>
  )
}
