import type { QueryClient } from '@tanstack/react-query'
import { get } from '../../lib/api'

/** The two tabs (owner, 23 Dec 2026: "jaha buying karrahe uska uppar name rahega option buying or second me option selling"). */
export type Book = 'buy' | 'sell'

export const CHANNEL_KEY = ['channel-break'] as const
export const SELL_KEY = ['channel-break', 'sell'] as const
export const bookKey = (b: Book) => (b === 'sell' ? SELL_KEY : CHANNEL_KEY)

/** The tab last picked, kept in this browser: the page opens on it and lib/warm.ts fetches its data ahead. */
export const BOOK_KEY = 'channel.book'
export const savedBook = (): Book => {
  try { return localStorage.getItem(BOOK_KEY) === 'sell' ? 'sell' : 'buy' } catch { return 'buy' }   // private window: Option Buying
}

interface Delta { keys?: { hist: string; trades: string }; candles15_hist?: unknown[] | null; trades?: unknown[] | null }

/** GET /api/channel-break (b=sell: the Option Selling tab, its own trades and P&L), telling the server which 15-minute history and trade list
 * this browser already holds: an unchanged one comes back as null and the copy in hand is kept (a poll is ~40 KB instead of ~120 KB).
 * Shared with lib/warm.ts (fetched ahead). */
export async function loadChannel<T extends Delta>(qc: QueryClient, book: Book = 'buy'): Promise<T> {
  const prev = qc.getQueryData<T>(bookKey(book))
  const k = prev?.keys
  const qs = [book === 'sell' ? 'b=sell' : '', k ? `h=${encodeURIComponent(k.hist)}&t=${encodeURIComponent(k.trades)}` : ''].filter(Boolean).join('&')
  const d = await get<T>('/api/channel-break' + (qs ? `?${qs}` : ''))
  if (d.candles15_hist == null) d.candles15_hist = prev?.candles15_hist ?? []
  if (d.trades == null) d.trades = prev?.trades ?? []
  return d
}
