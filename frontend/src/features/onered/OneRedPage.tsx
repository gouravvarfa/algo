import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createChart, type AutoscaleInfo, type IChartApi, type IPriceLine, type ISeriesApi, type UTCTimestamp } from 'lightweight-charts'
import { useEffect, useRef, useState } from 'react'
import { get, post } from '../../lib/api'

interface Call { symbol: string; strike: number; expiry: string; ltp: number }
interface Plan { t: string; high: number; low: number; risk_pts: number; lots: number; qty: number; risk_rs: number; budget: number
  premium: number | null; premium_rs: number | null; target: number; cash_capped: boolean; call?: Call }
interface Pos { level?: number; lock?: string | null; next?: string; entered: string; symbol: string; strike: number; expiry: string; entry: number; nifty_entry: number; stop: number; target: number
  lots: number; qty: number; risk_rs: number; premium_rs: number; ltp: number | null; nifty: number | null; open_pnl: number | null; exit_due?: string }
interface Trade { id: string; entered: string; exited: string; symbol: string; entry: number; exit: number; nifty_entry: number; nifty_exit: number | null
  lots: number; qty: number; why: string; pnl: number; premium_rs: number; risk_rs: number; stop: number; level?: number }
interface Data { enabled: boolean; capital: number; risk_pct: number; lot_size: number; nifty: number | null; greens: number; setup: Plan | null
  position: Pos | null; trades: Trade[]; booked: number; wins: number; count: number; signal_log: { t: string; msg: string }[]; log: { t: string; msg: string }[]
  rules: { min_greens: number; rr: number; last_entry: string; exit_at: string; delta: number; fresh?: FreshRules }; watch?: string | null; compare?: Compare }

interface CmpTrade extends Trade { charges: number; slippage: number }
interface Note { t: string; msg: string }
/** What the 10★ rules read now (24 Dec 2026): ADX, the 10 EMA, the armed setup's ADX / volume, a candidate whose volume is being checked. */
interface Fresh { adx: number | null; ema: number | null; vol_x: number | null; red_adx: number | null; pending: { t: string; high: number; low: number; adx: number } | null
  nifty_entry: number | null; why: string | null; log: Note[]; book_log: Note[] }
interface FreshRules { tf: number; greens: number; adx_n: number; adx_max: number; vol_mult: number; vol_base: number; ema: number; delta: number }
interface CmpRow { tf: number; count: number; wins: number; gross: number; charges: number; slippage: number; net: number; greens: number; watch: string | null
  setup: { t: string; high: number; low: number } | null
  position: { entered: string; symbol: string; entry: number; stop: number; target: number | null; lots: number; qty: number; lock: string | null; next: string; ltp: number | null; open_pnl: number | null } | null
  trades: CmpTrade[]; fresh?: Fresh }
interface Compare { since: string; rows: CmpRow[] }

/** The books on the page: 3 / 5 / 15-minute One Red and the 10★ Fresh trend book (key 10, on NIFTY's 3-minute candles). */
export const FRESH = 10
const BOOKS = [3, 5, 15]                 // the One Red tab's books; 10★ has its own tab (owner, 24 Dec 2026: "10 * ko alag tab me kardo")
const label = (x: number) => (x === FRESH ? '10★' : `${x} min`)
const candleOf = (x: number) => (x === FRESH ? 3 : x)

export interface Candle { time: number; open: number; high: number; low: number; close: number }
export interface Line { price: number; title: string; color: string }
interface ChartData { call: { symbol: string; strike: number; expiry: string } | null; candles: Candle[]; entry: number | null; ltp?: number | null; held?: boolean
  lots?: number | null; qty?: number | null; source?: string; lines?: Line[]; nifty?: { candles: Candle[]; lines: Line[] } }

/** Time left in the forming candle of `tf` minutes (candles start at 09:15 IST, which is on the 3, 5 and 15-minute grid of the day), every second. */
export function Countdown({ tf = 3 }: { tf?: number }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => { const id = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(id) }, [])
  const len = tf * 60
  const left = len - (Math.floor(now / 1000 + 19_800) % len)          // IST = UTC + 5:30
  const mm = Math.floor(left / 60), ss = String(left % 60).padStart(2, '0')
  return <span title={`time left in this ${tf}-minute candle`} style={{ fontVariantNumeric: 'tabular-nums', fontWeight: 700, fontSize: 14, padding: '2px 8px', borderRadius: 6,
    background: left <= 10 ? 'var(--danger)' : 'var(--surface-2, #eef1f6)', color: left <= 10 ? '#fff' : 'inherit' }}>⏱ {mm}:{ss}</span>
}

/** A big coloured label, so the option chart and the index chart are told apart at a glance. */
export function Tag({ text, bg }: { text: string; bg: string }) {
  return <span style={{ background: bg, color: '#fff', borderRadius: 6, padding: '3px 10px', marginRight: 10, fontSize: 13, fontWeight: 700, letterSpacing: 0.5 }}>{text}</span>
}

/** One live candle chart with price lines (the lines are redrawn on every refresh; the view is fitted when `fitKey` changes). */
export function Candles({ candles, lines, fitKey, height, noWicks = false, last }: { candles: Candle[]; lines: Line[]; fitKey: string; height: number; noWicks?: boolean; last?: number }) {
  const host = useRef<HTMLDivElement>(null)
  const chart = useRef<IChartApi | null>(null)
  const series = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const pls = useRef<IPriceLine[]>([])
  const key = useRef('')
  const prices = useRef<number[]>([])

  useEffect(() => {
    const el = host.current
    if (!el) return
    const css = getComputedStyle(document.documentElement)
    const v = (n: string, f: string) => css.getPropertyValue(n).trim() || f
    const border = v('--border', '#dfe4ec'), muted = v('--text-muted', '#66748a'), up = v('--success', '#0a8a58'), down = v('--danger', '#d02d3c')
    const c = createChart(el, { autoSize: true, layout: { background: { color: 'transparent' }, textColor: muted, fontSize: 11, attributionLogo: false },
      crosshair: { mode: 0 }, grid: { vertLines: { color: border }, horzLines: { color: border } }, rightPriceScale: { borderColor: border, minimumWidth: 70 },
      timeScale: { borderColor: border, timeVisible: true, secondsVisible: false, rightOffset: 4 } })
    series.current = c.addCandlestickSeries({ upColor: up, downColor: down, wickUpColor: up, wickDownColor: down, wickVisible: !noWicks, borderVisible: false,
      // the price scale also takes in the lines (entry, stop, next level): a line outside the candles' range is still on screen
      autoscaleInfoProvider: (base: () => AutoscaleInfo | null) => {
        const r = base()
        const ps = prices.current
        if (!r || !r.priceRange || !ps.length) return r
        return { ...r, priceRange: { minValue: Math.min(r.priceRange.minValue, ...ps), maxValue: Math.max(r.priceRange.maxValue, ...ps) } }
      } })
    chart.current = c
    key.current = ''
    return () => { c.remove(); chart.current = null; series.current = null; pls.current = [] }
  }, [])

  useEffect(() => {
    const s = series.current
    if (!s) return
    s.setData(candles.map((x) => ({ ...x, time: x.time as UTCTimestamp })))
    if (fitKey !== key.current && candles.length) {
      key.current = fitKey
      if (last) chart.current?.timeScale().setVisibleLogicalRange({ from: Math.max(0, candles.length - last), to: candles.length + 3 })   // zoomed in on the newest candles
      else chart.current?.timeScale().fitContent()
    }
    prices.current = lines.map((l) => l.price)
    pls.current.forEach((pl) => s.removePriceLine(pl))
    pls.current = lines.map((l) => s.createPriceLine({ price: l.price, color: l.color, lineWidth: 2, lineStyle: 2, axisLabelVisible: true, title: l.title }))
  }, [candles, lines, fitKey])

  return <div ref={host} style={{ height, marginTop: 8 }} />
}

/** The ATM call (the open call while a trade is held) and NIFTY, 3-minute, live: the day's candles from the person's data source (Sahi or
 * Angel One) with the ticks moving the newest candle every 2 seconds; the lots, the buy price, the stop and the next level drawn as lines. */
function Charts({ tf, setTf, compare, books }: { tf: number; setTf: (x: number) => void; compare?: Compare; books: number[] }) {
  const q = useQuery({ queryKey: ['one-red-chart', tf], queryFn: () => get<ChartData>(`/api/one-red/chart?tf=${tf}`), refetchInterval: 2_000, retry: 1 })
  const d = q.data
  const row = compare?.rows.find((r) => r.tf === tf)
  const fresh = tf === FRESH
  const ctf = candleOf(tf)
  const callLines: Line[] = d?.lines ?? (d?.entry != null ? [{ price: d.entry, title: `BUY ${d.lots} lots (${d.qty})`, color: '#2563eb' }] : [])
  return (
    <>
      <div className="card" style={{ paddingBottom: 10 }}>
        <div className="row" style={{ gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <b>Charts of:</b>
          {books.length > 1 ? books.map((x) => <button key={x} className={x === tf ? 'btn primary' : 'btn'} onClick={() => setTf(x)}>{label(x)}</button>) : <b>{label(tf)}</b>}
          {row && <span className="sub">
            {row.position ? <>OPEN {row.position.symbol} {row.position.lots} lots @ {num(row.position.entry)} · SL {fresh ? 'NIFTY ' : ''}{num(row.position.stop)}{row.position.lock ? ` (${row.position.lock} locked)` : ''}{fresh ? ` · out below the 10 EMA ${num(row.fresh?.ema)}` : ''} · <b style={{ color: tone(row.position.open_pnl) }}>{rs(row.position.open_pnl)}</b></>
              : row.setup ? <>Setup {row.setup.t.slice(11)}: BUY {fresh ? 'on a 3-min close above' : 'above'} {num(row.setup.high)}, SL {fresh ? 'NIFTY ' : ''}{num(row.setup.low)}</>
              : row.fresh?.pending ? <>Red {row.fresh.pending.t.slice(11)}: the future's volume is being checked</>
              : <>waiting · green run {row.greens}</>}
            {` · ${row.count} trades · net ${rs(row.net)}`}</span>}
        </div>
      </div>
      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <h3 style={{ margin: 0 }}><Tag text={`OPTION · CALL PREMIUM · ${ctf} MIN${fresh ? ' · 10★' : ''}`} bg="#7c3aed" />{d?.call ? `Trade chart (entry, SL${fresh ? '' : ', levels'}) · ${d.held ? 'open call' : 'ATM call'} ${d.call.symbol}` : 'Option chart · ATM call'}{d?.ltp != null ? ` · ${d.ltp.toFixed(2)}` : ''}
            {d?.held && d.lots ? ` · ${d.lots} lots (${d.qty})` : ''}</h3>
          <span className="row" style={{ gap: 8, alignItems: 'center' }}><Countdown tf={ctf} /><span className="sub">{ctf} min · live{d?.source ? ` · ${d.source}` : ''}</span></span>
        </div>
        {d && !d.call && <p className="sub">The ATM call appears once NIFTY's option chain is live (market hours).</p>}
        <Candles candles={d?.candles ?? []} lines={callLines} fitKey={`${d?.call?.symbol ?? ''}-${tf}`} height={320} />
      </div>
      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <h3 style={{ margin: 0 }}><Tag text={`INDEX · NIFTY · ${ctf} MIN${fresh ? ' · 10★' : ''}`} bg="#0f766e" />{fresh
            ? 'NIFTY 50 spot · the 10★ rules read these candles (entry on a close above, SL, 10 EMA)'
            : 'NIFTY 50 spot (only to look at: no entry from this chart)'}</h3>
          <span className="row" style={{ gap: 8, alignItems: 'center' }}><Countdown tf={ctf} /><span className="sub">{ctf} min · live</span></span>
        </div>
        <Candles candles={d?.nifty?.candles ?? []} lines={d?.nifty?.lines ?? []} fitKey={`nifty-${tf}`} height={320} />
      </div>
    </>
  )
}

const FRESH_DEFAULT: FreshRules = { tf: 3, greens: 3, adx_n: 14, adx_max: 20, vol_mult: 1.5, vol_base: 20, ema: 10, delta: 0.5 }

/** The 10★ "Fresh trend" book (24 Dec 2026): its rules, big, and what they read now (ADX, the 10 EMA, the setup or the open trade, its notes). */
function FreshCard({ row, rules, riskPct }: { row?: CmpRow; rules?: FreshRules; riskPct: number }) {
  const r = rules ?? FRESH_DEFAULT
  const f = row?.fresh
  const p = row?.position, s = row?.setup
  const state = p ? `OPEN ${p.symbol} · ${p.lots} lots @ ${num(p.entry)} · SL NIFTY ${num(p.stop)} · out on a 3-min close below the ${r.ema} EMA`
    : s ? `ARMED · red ${s.t.slice(11)} · BUY on a 3-min close above ${num(s.high)} · SL NIFTY ${num(s.low)} · ADX ${num(f?.red_adx)} · volume ${num(f?.vol_x)}×`
    : f?.pending ? `Red ${f.pending.t.slice(11)} (ADX ${num(f.pending.adx)}): the future's volume is being checked`
    : `Waiting for ${r.greens}+ green candles, then a red`
  return (
    <div className="card" style={{ borderLeft: '4px solid #b45309' }}>
      <h3 style={{ marginTop: 0 }}>10★ Fresh trend · NIFTY {r.tf}-min · PAPER</h3>
      <ol style={{ margin: '4px 0 10px 20px', padding: 0, lineHeight: 1.55, fontSize: 15 }}>
        <li><b>Setup:</b> {r.greens}+ green {r.tf}-min NIFTY candles in a row (a doji neither counts nor breaks the run), then the first red. Its high and low are marked.</li>
        <li><b>10★ filter</b> at the red's close: ADX({r.adx_n}) below {r.adx_max}, and the rally's green candles averaged {r.vol_mult}× the volume of the {r.vol_base} candles before them (NIFTY future's volume).</li>
        <li><b>Entry:</b> a {r.tf}-min candle <b>closes</b> above the red high (a touch is not enough) → BUY the ATM call at that close. A red candle closing first cancels the setup.</li>
        <li><b>Stop:</b> NIFTY trades below the red low → the call is sold.</li>
        <li><b>Exit:</b> a {r.tf}-min close below the {r.ema} EMA → sold at the next candle's open. No fixed target.</li>
        <li>No setup or entry after 15:00 · out at 15:15 · fresh each day · lots = {riskPct}% of capital ÷ ({r.delta} × NIFTY points to the red low × lot).</li>
      </ol>
      <div className="row" style={{ gap: 24, flexWrap: 'wrap' }}>
        <div><div className="sub">ADX({r.adx_n}) now</div><b style={{ fontSize: 18, color: f?.adx != null && f.adx < r.adx_max ? 'var(--success)' : 'inherit' }}>{num(f?.adx)}</b></div>
        <div><div className="sub">{r.ema} EMA now</div><b style={{ fontSize: 18 }}>{num(f?.ema)}</b></div>
        <div><div className="sub">Green run</div><b style={{ fontSize: 18 }}>{row?.greens ?? 0}</b></div>
        <div style={{ flex: '1 1 320px' }}><div className="sub">Now</div><b>{state}</b></div>
      </div>
      {f?.why && <p className="sub" style={{ color: 'var(--danger)', margin: '8px 0 0' }}>{f.why}</p>}
      {(f?.log?.length ?? 0) > 0 && (
        <div className="sub" style={{ marginTop: 10, maxHeight: 150, overflowY: 'auto' }}>
          {f!.log.slice(0, 15).map((n, i) => <div key={i}>{n.t.slice(11, 19)} · {n.msg}</div>)}
        </div>
      )}
    </div>
  )
}

const rs = (v: number | null | undefined) => (v == null ? '–' : (v < 0 ? '-₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN'))
const num = (v: number | null | undefined) => (v == null ? '–' : v.toLocaleString('en-IN', { maximumFractionDigits: 2 }))
const tone = (v: number | null | undefined) => ((v ?? 0) >= 0 ? 'var(--success)' : 'var(--danger)')

const why = (w: string) => (w === 'STOP' ? 'Stop-loss' : w.startsWith('TRAIL') ? `Trail ${w.slice(6)} locked` : w === '15:15' ? '15:15 exit'
  : w === 'EMA10' ? 'Below 10 EMA' : w === 'NEXT DAY' ? 'Next day' : w)

/** The 5- or 15-minute (or 10★) book's own trades (owner, 19 Dec 2026: "trade sab ke alag alag hone, ek me nhi"). Net = paper P&L minus the
 * estimated charges and slippage. */
function BookHistory({ row, tf }: { row?: CmpRow; tf: number }) {
  const name = tf === FRESH ? '10★' : `${tf}-minute`
  if (!row) return <p className="sub">No {name} book yet.</p>
  return (
    <>
      <p className="sub" style={{ margin: '6px 0 0' }}>{row.count} trades · {row.wins} wins · P&amp;L <b style={{ color: tone(row.gross) }}>{rs(row.gross)}</b>
        {' '}· costs (est.) {rs(-(row.charges + row.slippage))} · net <b style={{ color: tone(row.net) }}>{rs(row.net)}</b></p>
      {row.trades.length === 0 ? <p className="sub">No {name} trade yet.</p> : (
        <div style={{ overflowX: 'auto', marginTop: 8 }}>
          <table className="table">
            <thead><tr><th>Day</th><th>In</th><th>Out</th><th>Call</th><th>Lots (qty)</th><th>Buy @</th><th>Sell @</th><th>Result</th><th>P&amp;L</th><th>Costs (est.)</th><th>Net</th></tr></thead>
            <tbody>{row.trades.map((t) => (
              <tr key={t.id}>
                <td>{t.entered.slice(5, 10)}</td><td>{t.entered.slice(11, 19)}</td><td>{t.exited.slice(11, 19)}</td><td>{t.symbol}</td>
                <td>{t.lots} ({t.qty})</td><td>{num(t.entry)}</td><td>{num(t.exit)}</td><td>{why(t.why)}</td>
                <td style={{ color: tone(t.pnl), fontWeight: 600 }}>{rs(t.pnl)}</td><td>{rs(-(t.charges + t.slippage))}</td>
                <td style={{ color: tone(t.pnl - t.charges - t.slippage), fontWeight: 700 }}>{rs(t.pnl - t.charges - t.slippage)}</td></tr>))}</tbody>
          </table>
        </div>
      )}
    </>
  )
}

/** One Red (owner, 18 Dec 2026): NIFTY 3-minute "2+ greens then one red" setups, BUY the NIFTY ATM call above the red high.
 * Lots = risk% of the capital / (ATM delta x stop points x lot), shown the moment a setup forms. PAPER only. */
export default function OneRedPage() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['one-red'], queryFn: () => get<Data>('/api/one-red'), refetchInterval: 3_000, retry: false })
  const settings = useMutation({ mutationFn: (b: { enabled?: boolean; capital?: number; risk_pct?: number }) => post('/api/one-red/settings', b),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['one-red'] }) })
  const [cap, setCap] = useState('')
  const [risk, setRisk] = useState('')
  const [tf, setTf] = useState(3)
  const [tab] = useState<'one' | 'fresh'>('fresh')      // owner, 24 Dec 2026: "one red me bus 10 star rehnedo baki 3 5 15 hata dena": only 10★ is shown
  const d = q.data
  if (q.isError) return <div className="page"><div className="card"><h2>One Red</h2><p className="sub">Could not load. Please refresh.</p></div></div>
  if (!d) return <div className="page"><div className="skeleton" style={{ height: 140 }} /></div>
  const s = d.setup, p = d.position
  const tabs = null
  if (tab === 'fresh') {
    const row = d.compare?.rows.find((r) => r.tf === FRESH)
    const fp = row?.position
    return (
      <div className="page">
        {tabs}
        <div className="row" style={{ gap: 24, flexWrap: 'wrap', alignItems: 'center', marginBottom: 12 }}>
          <div><div className="sub">NIFTY</div><b style={{ fontSize: 20 }}>{num(d.nifty)}</b></div>
          <div><div className="sub">10★ trades / wins</div><b>{row?.count ?? 0} / {row?.wins ?? 0}</b></div>
          <div><div className="sub">10★ net (after est. costs)</div><b style={{ color: tone(row?.net) }}>{rs(row?.net ?? 0)}</b></div>
          <div><div className="sub">Status</div><b style={{ color: d.enabled ? 'var(--success)' : 'var(--danger)' }}>{d.enabled ? 'ON' : 'OFF'}</b></div>
          <div><div className="sub">Capital · risk</div><b>{rs(d.capital)} · {d.risk_pct}%</b></div>
          <button className={d.enabled ? 'btn' : 'btn primary'} disabled={settings.isPending} onClick={() => settings.mutate({ enabled: !d.enabled })}>
            {d.enabled ? 'Switch OFF' : 'Switch ON (paper)'}</button>
        </div>
        <FreshCard row={row} rules={d.rules.fresh} riskPct={d.risk_pct} />
        <Charts tf={FRESH} setTf={setTf} compare={d.compare} books={[]} />
        {fp && (
          <div className="card">
            <h3 style={{ marginTop: 0 }}>Open 10★ trade (paper)</h3>
            <div className="row" style={{ gap: 24, flexWrap: 'wrap' }}>
              <div><div className="sub">Call</div><b>{fp.symbol}</b></div>
              <div><div className="sub">Bought</div><b>{fp.entered.slice(11, 16)} @ {num(fp.entry)}</b></div>
              <div><div className="sub">Now</div><b>{num(fp.ltp)}</b></div>
              <div><div className="sub">Lots (qty)</div><b>{fp.lots} ({fp.qty})</b></div>
              <div><div className="sub">Stop (NIFTY red low)</div><b style={{ color: 'var(--danger)' }}>{num(fp.stop)}</b></div>
              <div><div className="sub">Out below the 10 EMA</div><b>{num(row?.fresh?.ema)}</b></div>
              <div><div className="sub">Open P&amp;L</div><b style={{ fontSize: 20, color: tone(fp.open_pnl) }}>{rs(fp.open_pnl)}</b></div>
            </div>
          </div>
        )}
        <div className="card">
          <h3 style={{ margin: 0 }}>History (paper) · 10★</h3>
          <BookHistory row={row} tf={FRESH} />
        </div>
      </div>
    )
  }

  return (
    <div className="page">
      {tabs}
      <div className="card" style={{ borderLeft: '4px solid var(--danger)' }}>
        <div className="row" style={{ alignItems: 'center', gap: 16, flexWrap: 'wrap', justifyContent: 'space-between' }}>
          <div>
            <h2 style={{ margin: 0 }}>One Red · NIFTY ATM Call · PAPER</h2>
            <div className="sub">Read on the ATM call's own 3-min premium chart{d.watch ? ` (${d.watch})` : ''}: {d.rules.min_greens}+ green candles, then one red → BUY that ATM call when its premium trades above the red high ·
              stop = red low (premium) · trailing: at 1:1.5 the stop locks at 1:1.5, then 1:2, 1:3, 1:4 … · no follow-through: only the candle right after the red may enter, and it must open above the red low and not go more than 1 point below it · no entry after {d.rules.last_entry}, exit {d.rules.exit_at} ·
              lots = {d.risk_pct}% of capital ÷ (stop premium points × lot) · only the ATM call is bought, never a future</div>
            <div className="sub" style={{ marginTop: 4 }}>Also running, each with its own paper book: the same rules on 5 and 15-min candles, and <b>10★ Fresh trend</b> on NIFTY's
              3-min candles (3+ greens then a red, ADX below 20, rally volume 1.5×, entry on a close above, out below the 10 EMA): its own tab "10★ Fresh trend" above.</div>
          </div>
          <button className={d.enabled ? 'btn' : 'btn primary'} disabled={settings.isPending} onClick={() => settings.mutate({ enabled: !d.enabled })}>
            {d.enabled ? 'Switch OFF' : 'Switch ON (paper)'}</button>
        </div>
        <div className="row" style={{ gap: 24, marginTop: 12, flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <div><div className="sub">NIFTY</div><b style={{ fontSize: 20 }}>{num(d.nifty)}</b></div>
          <div><div className="sub">Booked (paper)</div><b style={{ color: tone(d.booked) }}>{rs(d.booked)}</b></div>
          <div><div className="sub">Trades / wins</div><b>{d.count} / {d.wins}</b></div>
          <div><div className="sub">Green run now</div><b>{d.greens}</b></div>
          <div><div className="sub">Status</div><b style={{ color: d.enabled ? 'var(--success)' : 'var(--danger)' }}>{d.enabled ? 'ON' : 'OFF'}</b></div>
          <div>
            <div className="sub">Capital (risk per trade {rs(d.capital * d.risk_pct / 100)})</div>
            <div className="row" style={{ gap: 6 }}>
              <input className="input" style={{ width: 130 }} placeholder={String(d.capital)} value={cap} onChange={(e) => setCap(e.target.value.replace(/[^0-9]/g, ''))} />
              <input className="input" style={{ width: 70 }} placeholder={`${d.risk_pct}%`} value={risk} onChange={(e) => setRisk(e.target.value.replace(/[^0-9.]/g, ''))} />
              <button className="btn" disabled={(!cap && !risk) || settings.isPending}
                onClick={() => { settings.mutate({ ...(cap ? { capital: Number(cap) } : {}), ...(risk ? { risk_pct: Number(risk) } : {}) }); setCap(''); setRisk('') }}>Save</button>
            </div>
          </div>
        </div>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Setup now (3 min)</h3>
        {!s ? <p className="sub">No setup: waiting for {d.rules.min_greens}+ green 3-minute candles followed by one red.</p> : (
          <div className="row" style={{ gap: 24, flexWrap: 'wrap' }}>
            <div><div className="sub">Red candle</div><b>{s.t.slice(11)}</b></div>
            <div><div className="sub">BUY above (premium)</div><b style={{ color: 'var(--success)' }}>{num(s.high)}</b></div>
            <div><div className="sub">Stop (premium)</div><b style={{ color: 'var(--danger)' }}>{num(s.low)}</b></div>
            <div><div className="sub">1:1.5 (stop locks here)</div><b>{num(s.target)}</b></div>
            <div><div className="sub">Stop points</div><b>{num(s.risk_pts)}</b></div>
            <div><div className="sub">ATM call</div><b>{s.call ? `${s.call.symbol} @ ${num(s.call.ltp)}` : '–'}</b></div>
            <div><div className="sub">Lots (qty)</div><b style={{ fontSize: 20 }}>{s.lots} ({s.qty})</b></div>
            <div><div className="sub">Risk at stop</div><b>{rs(s.risk_rs)} of {rs(s.budget)}</b></div>
            <div><div className="sub">Premium used</div><b>{rs(s.premium_rs)}{s.premium_rs ? ` (${((s.premium_rs / d.capital) * 100).toFixed(1)}%)` : ''}</b></div>
            {s.cash_capped && <div className="sub" style={{ color: 'var(--danger)' }}>Lots cut to what the capital pays for</div>}
          </div>
        )}
      </div>

      <Charts tf={tf} setTf={setTf} compare={d.compare} books={BOOKS} />

      {p && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Open trade (paper)</h3>
          <div className="row" style={{ gap: 24, flexWrap: 'wrap' }}>
            <div><div className="sub">Call</div><b>{p.symbol}</b></div>
            <div><div className="sub">Bought</div><b>{p.entered.slice(11, 16)} @ {num(p.entry)}</b></div>
            <div><div className="sub">Now</div><b>{num(p.ltp)}</b></div>
            <div><div className="sub">Lots (qty)</div><b>{p.lots} ({p.qty})</b></div>
            <div><div className="sub">Premium</div><b>{rs(p.premium_rs)}</b></div>
            <div><div className="sub">NIFTY entry / now</div><b>{num(p.nifty_entry)} / {num(p.nifty)}</b></div>
            <div><div className="sub">Stop now (premium)</div><b style={{ color: 'var(--danger)' }}>{num(p.stop)}{p.lock ? ` (${p.lock} locked)` : ''}</b></div>
            <div><div className="sub">Next level {p.next ?? '1:1.5'}</div><b>{num(p.target)}</b></div>
            <div><div className="sub">Open P&amp;L</div><b style={{ fontSize: 20, color: tone(p.open_pnl) }}>{rs(p.open_pnl)}</b></div>
            {p.exit_due && <div className="sub" style={{ color: 'var(--danger)' }}>Exit ({p.exit_due}) waits for a call price</div>}
          </div>
        </div>
      )}

      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <h3 style={{ margin: 0 }}>History (paper) · {label(tf)}</h3>
          <span className="row" style={{ gap: 8, alignItems: 'center' }}>
            {BOOKS.map((x) => <button key={x} className={x === tf ? 'btn primary' : 'btn'} onClick={() => setTf(x)}>{label(x)}</button>)}
          </span>
        </div>
        {tf === 3 ? <>
          <p className="sub" style={{ margin: '6px 0 0' }}>{d.count} trades · {d.wins} wins · booked <b style={{ color: tone(d.booked) }}>{rs(d.booked)}</b></p>
          {d.trades.length === 0 ? <p className="sub">No 3-minute trade yet.</p> : (
            <div style={{ overflowX: 'auto', marginTop: 8 }}>
              <table className="table">
                <thead><tr><th>Day</th><th>In</th><th>Out</th><th>Call</th><th>Lots (qty)</th><th>Buy @</th><th>Sell @</th><th>Premium</th><th>Risk</th>
                  <th>NIFTY in → out</th><th>Stop at exit</th><th>Result</th><th>P&amp;L</th></tr></thead>
                <tbody>{d.trades.map((t) => (
                  <tr key={t.id}>
                    <td>{t.entered.slice(5, 10)}</td><td>{t.entered.slice(11, 19)}</td><td>{t.exited.slice(11, 19)}</td><td>{t.symbol}</td>
                    <td>{t.lots} ({t.qty})</td><td>{num(t.entry)}</td><td>{num(t.exit)}</td><td>{rs(t.premium_rs)}</td><td>{rs(t.risk_rs)}</td>
                    <td>{num(t.nifty_entry)} → {num(t.nifty_exit)}</td><td>{num(t.stop)}</td>
                    <td>{why(t.why)}</td>
                    <td style={{ color: tone(t.pnl), fontWeight: 600 }}>{rs(t.pnl)}</td></tr>))}</tbody>
              </table>
            </div>
          )}
        </> : <BookHistory row={d.compare?.rows.find((r) => r.tf === tf)} tf={tf} />}
      </div>
    </div>
  )
}
