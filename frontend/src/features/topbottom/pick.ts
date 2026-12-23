import type { Overview } from '../../lib/types'

type Item = Overview['items'][number]

/** The daily futures strategies of an overview, one per symbol (the symbol tabs of the Top Bottom page); `only`: just these ids (Real
 * Trades, Auto Stocks). Shared with lib/warm.ts, so the data fetched ahead is the data the page shows. */
export function futuresOf(ov: Overview | undefined, only?: string[]): Item[] {
  const all1d = (ov?.items ?? []).filter((i, n, all) => i.instrument.timeframe === '1D' && !!i.instrument.expiry && all.findIndex((o) => o.instrument.symbol === i.instrument.symbol && o.instrument.timeframe === '1D') === n)
  return only ? all1d.filter((i) => only.includes(i.instrument.id)) : all1d
}

/** The tab shown: the symbol asked for (?s=), else the first (Real Trades / Auto Stocks), else the BankNifty one, else the first. */
export function pickInstrument(futures: Item[], asked: string | null, only?: string[]): Item | undefined {
  const want = (asked ?? (only ? futures[0]?.instrument.symbol ?? '' : 'BANKNIFTY')).toUpperCase()
  const bank = futures.find((i) => i.instrument.symbol === 'BANKNIFTY')
  return futures.find((i) => i.instrument.symbol === want) ?? (only ? futures[0] : bank ?? futures[0])
}
