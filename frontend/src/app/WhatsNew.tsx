import { useEffect, useRef, useState } from 'react'

/** "What's new" (owner, 23 Dec 2026: "jo jo naya kiya uska pop dena front par jaise dusre tool dete hai, 5 sec me chale jayega", "pop toh
 * samne aaye main front me"): after an update every browser shows the newest note once, in the middle of the screen in front of the page,
 * for 5 seconds (the bar at its foot runs down; the pointer on it holds it; a click outside, ✕ or Esc closes it). When something new ships,
 * put its note at the TOP of NOTES with a new id; the older ones stay as the record. */
export const NOTES: { id: string; title: string; items: string[] }[] = [
  {
    id: '2026-12-23-one-red-entry',
    title: "What's new",
    items: [
      'Channel Break: a channel break is no entry by itself now. After a break UP the app waits for a One Red on 3 minutes (a red candle after green ones, its high above the channel) and buys on the tick the next candle crosses its high; a break DOWN the mirror with a One Green.',
      'No follow-through: if the next candle opens under the One Red\'s low or goes more than 1 pt under it, that One Red is dropped and the app waits for the next one. Entries until 14:30.',
      'Stop at the One Red\'s low (One Green\'s high). At 1:1.5 the stop moves to 1:1.5, then to 1:2, 1:3 and on; out at 15:15.',
      'The 3-minute chart: the channel the trade came from, every other break in grey, the One Red marked with its entry and stop lines, and the ENTRY arrow. Both tabs take the same entries. Paper only.',
    ],
  },
  {
    id: '2026-12-23-hedge-charts',
    title: "What's new",
    items: [
      'Option Selling: the hedge CALL and the hedge PUT have their own 3-minute charts now, under the option each one protects, before any trade.',
      'The chart headers stay still: a moving price no longer pushes a chart up and down.',
      'The option charts are ready when the page opens: their candles are fetched ahead, and so is the other tab.',
    ],
  },
  {
    id: '2026-12-23-cleaner-rules',
    title: "What's new",
    items: [
      'Channel Break: cleaner rules on top: Break UP and Break DOWN side by side, each a short numbered list of what is bought and sold.',
      'The options read as "PUT 25,300 · ₹100.30" (today\'s strikes and prices), no long exchange symbols; lighter, calmer fonts.',
      'Option Buying / Option Selling as one switch on top, like the Angel One / Sahi one; the charts fit a phone screen.',
    ],
  },
  {
    id: '2026-12-23-option-selling',
    title: "What's new",
    items: [
      'Channel Break: two tabs on top: Option Buying (as before) and Option Selling (new).',
      'Option Selling = directional hedge on the same channel breaks: break UP → buy the PUT hedge 300 pts lower, then sell the PUT one strike under the ATM; break DOWN → the same with CALLs.',
      'Time decay is now our profit; the same stop / 1:2 target / 15:15 exit on the future and the same risk per trade.',
      'Each tab has its own switch, its own trades and its own P&L.',
      'The rules of each tab are shown big at the top. Paper only.',
      'All charts: a two-finger pinch (or a trackpad pinch) zooms only the chart, never the whole page.',
      'The app updates itself after every update: an open page shows "Updating…" and reloads within about 15 seconds.',
    ],
  },
  {
    id: '2026-12-23-smooth-charts',
    title: "What's new",
    items: [
      'Channel Break: 4 charts: 15-min support / resistance · 3-min channel with the same lines · ATM CALL · ATM PUT.',
      'Smooth live charts: the candles move with every tick, no jumps, your zoom stays (click a chart to zoom with the wheel).',
      'Charts open at once: Channel Break, Top Bottom and Auto Stocks.',
      'Open pages never slow down the trades in the live market.',
      'Channel Break data comes from your own source: Sahi or Angel One.',
      "Weekly Hedge: the hand-drawn lines are removed; the system's lines stay.",
    ],
  },
]

const KEY = 'whatsnew.seen'
export const SHOW_MS = 5000

export function WhatsNew() {
  const [note, setNote] = useState(() => {
    try { return localStorage.getItem(KEY) === NOTES[0]?.id ? null : NOTES[0] ?? null } catch { return null }
  })
  const left = useRef(SHOW_MS)
  const since = useRef(0)
  const timer = useRef<number | undefined>(undefined)
  const run = () => { window.clearTimeout(timer.current); since.current = Date.now(); timer.current = window.setTimeout(() => setNote(null), Math.max(0, left.current)) }
  const hold = () => { window.clearTimeout(timer.current); left.current -= Date.now() - since.current }
  useEffect(() => {
    if (!note) return
    try { localStorage.setItem(KEY, note.id) } catch { /* private window: shown each visit */ }
    left.current = SHOW_MS
    run()
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setNote(null) }
    document.addEventListener('keydown', onKey)
    return () => { window.clearTimeout(timer.current); document.removeEventListener('keydown', onKey) }
  }, [note]) // eslint-disable-line react-hooks/exhaustive-deps
  if (!note) return null
  return (
    <div className="wn-back" onClick={() => setNote(null)}>
      <div className="whatsnew" role="dialog" aria-labelledby="wn-title" onClick={(e) => e.stopPropagation()} onMouseEnter={hold} onMouseLeave={run}>
        <div className="wn-head"><b id="wn-title">✨ {note.title}</b><button type="button" className="wn-x" aria-label="Close" onClick={() => setNote(null)}>✕</button></div>
        <ul>{note.items.map((x) => <li key={x}>{x}</li>)}</ul>
        <div className="wn-bar" style={{ animationDuration: `${SHOW_MS}ms` }} />
      </div>
    </div>
  )
}
