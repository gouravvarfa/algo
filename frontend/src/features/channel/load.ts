import type { QueryClient } from '@tanstack/react-query'
import { get } from '../../lib/api'

export const CHANNEL_KEY = ['channel-break'] as const

interface Delta { keys?: { hist: string; trades: string }; candles15_hist?: unknown[] | null; trades?: unknown[] | null }

/** GET /api/channel-break, telling the server which 15-minute history and trade list this browser already holds: an unchanged one comes
 * back as null and the copy in hand is kept (a poll is ~40 KB instead of ~120 KB). Shared with lib/warm.ts (fetched ahead). */
export async function loadChannel<T extends Delta>(qc: QueryClient): Promise<T> {
  const prev = qc.getQueryData<T>(CHANNEL_KEY)
  const k = prev?.keys
  const d = await get<T>('/api/channel-break' + (k ? `?h=${encodeURIComponent(k.hist)}&t=${encodeURIComponent(k.trades)}` : ''))
  if (d.candles15_hist == null) d.candles15_hist = prev?.candles15_hist ?? []
  if (d.trades == null) d.trades = prev?.trades ?? []
  return d
}
