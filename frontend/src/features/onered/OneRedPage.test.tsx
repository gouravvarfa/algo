import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// a chart that takes any call (jsdom has no canvas)
vi.mock('lightweight-charts', () => {
  const any = (): unknown => new Proxy(() => any(), { get: (_t, k) => (k === 'then' ? undefined : any()), apply: () => any() })
  return { createChart: () => any() }
})

import OneRedPage from './OneRedPage'

const row = (tf: number) => ({ tf, count: 0, wins: 0, gross: 0, charges: 0, slippage: 0, net: 0, greens: 1, watch: 'NIFTY29DEC2625400CE', setup: null, position: null, trades: [] })
const DATA = {
  enabled: true, capital: 10_000_000, risk_pct: 1, lot_size: 65, nifty: 25_386.05, greens: 1,
  setup: { t: '2026-12-24 10:03', high: 205, low: 196, risk_pts: 9, lots: 170, qty: 11_050, risk_rs: 99_450, budget: 100_000, premium: 205,
    premium_rs: 2_265_250, target: 218.5, cash_capped: false, call: { symbol: 'NIFTY29DEC2625400CE', strike: 25_400, expiry: '2026-12-29', ltp: 201.5 } },
  position: null,
  trades: [{ id: 't1', entered: '2026-12-22 14:40:15', exited: '2026-12-22 14:55:37', symbol: 'NIFTY29DEC2625400CE', entry: 208.35, exit: 196.25, nifty_entry: 25_420,
    nifty_exit: 25_409.2, lots: 129, qty: 8_385, why: 'STOP', pnl: -101_458, premium_rs: 1_747_015, risk_rs: 99_362, stop: 196.5, level: 0 }],
  booked: -101_458, wins: 0, count: 1, signal_log: [{ t: '2026-12-24 10:06:00', msg: 'setup: NIFTY29DEC2625400CE red candle 10:03' }], log: [],
  rules: { min_greens: 1, rr: 1.5, last_entry: '15:00', exit_at: '15:15', delta: 1 }, watch: 'NIFTY29DEC2625400CE',
  compare: { since: '2026-12-21', rows: [row(3), row(5), row(15), { ...row(10), greens: 0,
    setup: { t: '2026-12-24 11:24', high: 25_431.5, low: 25_402 },
    fresh: { adx: 16.4, ema: 25_418.2, vol_x: 1.8, red_adx: 15.2, pending: null, nifty_entry: null, why: null,
      log: [{ t: '2026-12-24 11:27:01', msg: '10★ setup armed: red 11:24, ADX(14) 15.2, rally volume 1.80x the 20 candles before it' }], book_log: [] } }] },
}
const CHART = { call: { symbol: 'NIFTY29DEC2625400CE', strike: 25_400, expiry: '2026-12-29' }, candles: [], entry: null, ltp: 201.5, held: false, source: 'Angel One',
  lines: [{ price: 205, title: 'BUY above', color: '#2563eb' }], nifty: { candles: [], lines: [] }, tf: 3 }

const ok = (body: unknown) => Promise.resolve(new Response(JSON.stringify(body), { status: 200 }))

describe('One Red, back in the menu with its old rules (owner, 24 Dec 2026: "side bar me one red karke jo hamare purane rules the wah")', () => {
  const calls: { url: string; method: string; body?: string }[] = []
  beforeEach(() => {
    calls.length = 0
    vi.spyOn(globalThis, 'fetch').mockImplementation((u, init) => {
      calls.push({ url: String(u), method: init?.method ?? 'GET', body: init?.body as string | undefined })
      return ok(String(u).includes('/api/one-red/chart') ? CHART : DATA)
    })
  })
  afterEach(() => vi.restoreAllMocks())

  it('shows its rules, the waiting setup with its lots, its 3 / 5 / 15-minute charts and its own switch', async () => {
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><OneRedPage /></QueryClientProvider>)
    expect(await screen.findByRole('heading', { name: 'One Red · NIFTY ATM Call · PAPER' })).toBeInTheDocument()
    expect(screen.getAllByText(/1\+ green candles, then one red/).length).toBeGreaterThan(0)
    expect(screen.getAllByRole('button', { name: '3 min' }).length).toBeGreaterThan(0)
    expect(screen.getAllByRole('button', { name: '15 min' }).length).toBeGreaterThan(0)
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/one-red/chart?tf=3'))).toBe(true))
    fireEvent.click(screen.getByRole('button', { name: 'Switch OFF' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.includes('/api/one-red/settings') && c.body === JSON.stringify({ enabled: false }))).toBe(true))
  })

  it('the 10★ tab shows its rules, what they read now and its own 3-minute charts (owner, 24 Dec 2026)', async () => {
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><OneRedPage /></QueryClientProvider>)
    await screen.findByRole('heading', { name: 'One Red · NIFTY ATM Call · PAPER' })
    expect(screen.queryByRole('heading', { name: /10★ Fresh trend/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '10★ Fresh trend' }))
    expect(await screen.findByRole('heading', { name: '10★ Fresh trend · NIFTY 3-min · PAPER' })).toBeInTheDocument()
    expect(screen.getByText(/ADX\(14\) below 20/)).toBeInTheDocument()
    expect(screen.getByText(/ARMED · red 11:24 · BUY on a 3-min close above 25,431.5 · SL NIFTY 25,402/)).toBeInTheDocument()
    expect(screen.getByText('History (paper) · 10★')).toBeInTheDocument()
    expect(screen.getByText('10★ net (after est. costs)')).toBeInTheDocument()
    expect(screen.queryByText('Setup now (3 min)')).toBeNull()                    // its own tab: the 3-minute book is not on it
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/one-red/chart?tf=10'))).toBe(true))
  })
})
