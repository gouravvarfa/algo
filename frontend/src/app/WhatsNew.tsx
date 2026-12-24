import { useEffect, useRef, useState } from 'react'

/** "What's new" (owner, 23 Dec 2026: "jo jo naya kiya uska pop dena front par jaise dusre tool dete hai, 5 sec me chale jayega", "pop toh
 * samne aaye main front me"): after an update every browser shows the newest note once, in the middle of the screen in front of the page,
 * for 5 seconds (the bar at its foot runs down; the pointer on it holds it; a click outside, ✕ or Esc closes it). When something new ships,
 * put its note at the TOP of NOTES with a new id; the older ones stay as the record. */
export const NOTES: { id: string; title: string; items: string[] }[] = [
  {
    id: '2026-12-24-rsi-ha-option-charts',
    title: "What's new",
    items: [
      'RSI Heikin Ashi now reads its setups on the options themselves: the CALL setup on the ATM call\'s own 3-minute Heikin Ashi premium chart, the PUT setup on the ATM put\'s. RSI(28) near 30, then a LOW, a HIGH, and the premium breaking that HIGH buys that option; SL its LOW, 70% out at 1:1.15.',
      'The CALL and PUT charts sit side by side under the NIFTY chart, each with its RSI and its setup lines, and open zoomed in.',
      'One Red now runs only 10★ Fresh trend: the 3, 5 and 15-minute books are stopped and off the page. Their old trades stay saved.',
    ],
  },
  {
    id: '2026-12-24-rsi-heikin-ashi',
    title: "What's new",
    items: [
      'New in the menu: "RSI Heikin Ashi", a NIFTY 3-minute paper algo. The candles are Heikin Ashi without wicks, and every level is read on the candle body. RSI(28) with 30 / 70; near counts too (32 / 68).',
      'CALL: RSI oversold, then a LOW, then a HIGH, a small pullback, and NIFTY trading above that HIGH buys the ATM call at once. Stop = the LOW. PUT is the mirror: overbought, HIGH, LOW, a bounce, a break of the LOW buys the ATM put. Stop = the HIGH.',
      '70% is sold at 1:1.15; the rest keeps the original stop until the stop or 15:15. 1% risk of Rs 1 crore, one trade at a time, no entry after 15:00. Paper only.',
    ],
  },
  {
    id: '2026-12-24-one-red-10-star',
    title: "What's new",
    items: [
      'One Red has a new paper book with its own tab on the One Red page: "10★ Fresh trend", with its own trades and result. It reads NIFTY\'s 3-minute candles: 3+ greens, then a red, with ADX below 20 and the rally\'s volume 1.5× the 20 candles before it.',
      'Entry when a 3-minute candle closes above the red high: it buys the ATM call. Stop: NIFTY below the red low. Exit: a 3-minute close below the 10 EMA. No entry after 15:00, out at 15:15.',
      'It has its own trades and P&L, at 1% risk of Rs 1 crore. The 3, 5 and 15-minute books stay as they are. Paper only.',
    ],
  },
  {
    id: '2026-12-24-one-red-back',
    title: "What's new",
    items: [
      'One Red is back in the menu, with its old rules: on the NIFTY ATM call\'s own premium chart, 1+ green candles, then one red: BUY that call when its premium trades above the red high.',
      'Stop = the red low. Trailing: at 1:1.5 the stop locks at 1:1.5, then 1:2, 1:3 and on. No-follow rule kept. No entry after 15:00, out at 15:15.',
      'The 3, 5 and 15-minute books run side by side, 1% risk of Rs 1 crore. Its old trades are kept. Channel Break and Expiry Break stay as they are. Paper only.',
    ],
  },
  {
    id: '2026-12-23-expiry-break',
    title: "What's new",
    items: [
      'New algo in the menu: Expiry Break. It trades only on the NIFTY weekly expiry day, on the same channel breaks as Channel Break.',
      'It takes a break only in the direction of the run: a One Red or a rejection at a resistance → CALL, a One Green → PUT.',
      "It buys the option that expires that same day, 100 pts in the money. There is no fixed target: at 1:1.5 the stop moves to the entry, then it trails. It exits by 15:15.",
      'It has its own switch, trades and P&L. Channel Break stays as it was. Paper only.',
    ],
  },
  {
    id: '2026-12-23-break-entry-1-5',
    title: "What's new",
    items: [
      'Channel Break: back to the entry at the channel break: a 3-minute close above the channel buys the CALL side, a close below the PUT side, at that close. The One Red entry is removed.',
      'Stop 1 pt beyond the other side of the channel, as before.',
      'Profit is booked at 1:1.5 now (it was 1:2); out at 15:15. Both tabs, paper only.',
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
