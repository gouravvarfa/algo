import RsiHaPage from './RsiHaPage'

/** RSI HA v2 (owner, 28 Dec 2026): the same page as RSI Heikin Ashi, but its own paper book on the v2 rules — RSI 14, arm 35 / 65, and a
 * minimum-stop filter (the December backtest's best-supported improvements). Kept separate so the original stays untouched to compare. */
export default function RsiHa2Page() {
  return <RsiHaPage base="/api/rsi-ha2" kp="rsi-ha2" title="RSI HA v2 · RSI 14" />
}
