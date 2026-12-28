import type { QueryClient } from '@tanstack/react-query'
import { get } from './api'
import { autoStocksDataSource, ownDataSource, type DataSource } from './datasource'
import { EXPIRY_KEY, bookKey, loadChannel, savedBook } from '../features/channel/load'
import { futuresOf, pickInstrument } from '../features/topbottom/pick'

/** The chart pages open at once (owner, 23 Dec 2026: "charts turant open hojaye", also in market hours): their code and data are fetched
 * ahead, once the browser is idle after sign-in and again when the pointer or a finger is on the menu entry, so a page opens from what is
 * in hand and then goes on refreshing itself as before. The same read-only GETs, under the same query keys, the pages make; a failure is
 * ignored (the page asks again itself). */

export const KEEP = 30 * 60_000           // gcTime: a page's data stays in hand for 30 minutes after it is left (the default was 5)

const CODE: Record<string, () => Promise<unknown>> = {
  '/channel-break': () => import('../features/channel/ChannelPage'),
  '/expiry-break': () => import('../features/channel/ExpiryBreakPage'),
  '/one-red': () => import('../features/onered/OneRedPage'),
  '/rsi-ha': () => import('../features/rsiha/RsiHaPage'),
  '/rsi-ha2': () => import('../features/rsiha/RsiHa2Page'),
  '/top-bottom': () => import('../features/topbottom/TopBottomPage'),
  '/auto-stocks': () => import('../features/autostocks/AutoStocksPage'),
}

async function topBottom(qc: QueryClient, ds: DataSource, only?: string[]) {
  const ov = await qc.fetchQuery({ queryKey: ['tb', ds.key, 'overview'], queryFn: ds.overview, staleTime: 5_000, gcTime: KEEP })
  const f = pickInstrument(futuresOf(ov, only), null, only)
  if (!f) return
  const id = f.instrument.id
  await qc.prefetchQuery({ queryKey: ['tb', ds.key, 'snap', id], queryFn: () => ds.instrument(id), staleTime: 2_000, gcTime: KEEP })
  let tf = '1D'
  try { tf = localStorage.getItem('dash.tf') ?? '1D' } catch { /* private window */ }
  if (tf === '15m' && !ds.readOnly)
    await qc.prefetchQuery({ queryKey: ['tb', 'c15', id], queryFn: () => get(`/api/instruments/${id}/candles?minutes=15&days=10`), staleTime: 10_000, gcTime: KEEP })
}

const DATA: Record<string, (qc: QueryClient) => Promise<unknown>> = {
  '/channel-break': (qc) => {
    const b = savedBook()                 // the tab the page opens on (Option Buying / Option Selling); the page fetches the other one ahead
    return qc.prefetchQuery({ queryKey: bookKey(b), queryFn: () => loadChannel(qc, b), staleTime: 2_000, gcTime: KEEP })
  },
  '/expiry-break': (qc) => qc.prefetchQuery({ queryKey: EXPIRY_KEY, queryFn: () => loadChannel(qc, 'expiry'), staleTime: 2_000, gcTime: KEEP }),
  '/one-red': (qc) => Promise.all([                // the page opens on its 3-minute chart
    qc.prefetchQuery({ queryKey: ['one-red'], queryFn: () => get('/api/one-red'), staleTime: 2_000, gcTime: KEEP }),
    qc.prefetchQuery({ queryKey: ['one-red-chart', 3], queryFn: () => get('/api/one-red/chart?tf=3'), staleTime: 1_000, gcTime: KEEP }),
  ]),
  '/rsi-ha': (qc) => Promise.all([
    qc.prefetchQuery({ queryKey: ['rsi-ha'], queryFn: () => get('/api/rsi-ha'), staleTime: 2_000, gcTime: KEEP }),
    qc.prefetchQuery({ queryKey: ['rsi-ha-chart'], queryFn: () => get('/api/rsi-ha/chart'), staleTime: 1_000, gcTime: KEEP }),
    qc.prefetchQuery({ queryKey: ['rsi-ha-opt', 'CE'], queryFn: () => get('/api/rsi-ha/option?side=CE'), staleTime: 1_000, gcTime: KEEP }),
    qc.prefetchQuery({ queryKey: ['rsi-ha-opt', 'PE'], queryFn: () => get('/api/rsi-ha/option?side=PE'), staleTime: 1_000, gcTime: KEEP }),
  ]),
  '/rsi-ha2': (qc) => Promise.all([
    qc.prefetchQuery({ queryKey: ['rsi-ha2'], queryFn: () => get('/api/rsi-ha2'), staleTime: 2_000, gcTime: KEEP }),
    qc.prefetchQuery({ queryKey: ['rsi-ha2-chart'], queryFn: () => get('/api/rsi-ha2/chart'), staleTime: 1_000, gcTime: KEEP }),
    qc.prefetchQuery({ queryKey: ['rsi-ha2-opt', 'CE'], queryFn: () => get('/api/rsi-ha2/option?side=CE'), staleTime: 1_000, gcTime: KEEP }),
    qc.prefetchQuery({ queryKey: ['rsi-ha2-opt', 'PE'], queryFn: () => get('/api/rsi-ha2/option?side=PE'), staleTime: 1_000, gcTime: KEEP }),
  ]),
  '/top-bottom': (qc) => topBottom(qc, ownDataSource),
  '/auto-stocks': async (qc) => {
    const d = await qc.fetchQuery({ queryKey: ['auto-picks'], queryFn: () => get<{ items: { id: string }[] }>('/api/auto-picks'), staleTime: 10_000, gcTime: KEEP })
    if (d.items.length) await topBottom(qc, autoStocksDataSource, d.items.map((i) => i.id))
  },
}

const last: Record<string, number> = {}

/** Fetch one page's code and data ahead (at most every 2 s per page; data still fresh is not asked again). */
export function warm(qc: QueryClient, path: string): void {
  if (!CODE[path]) return
  const now = Date.now()
  if (now - (last[path] ?? 0) < 2000) return
  last[path] = now
  void CODE[path]().catch(() => undefined)
  void DATA[path]?.(qc).catch(() => undefined)
}

/** Once the browser is idle after sign-in: every chart page. Returns the cancel for an effect. */
export function warmAll(qc: QueryClient): () => void {
  const go = () => { for (const p of Object.keys(CODE)) warm(qc, p) }
  const w = window as Window & { requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number; cancelIdleCallback?: (id: number) => void }
  if (w.requestIdleCallback) {
    const id = w.requestIdleCallback(go, { timeout: 2500 })
    return () => w.cancelIdleCallback?.(id)
  }
  const id = window.setTimeout(go, 1200)
  return () => window.clearTimeout(id)
}
