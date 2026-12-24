import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('lightweight-charts', () => {
  const any = (): unknown => new Proxy(() => any(), { get: (_t, k) => (k === 'then' ? undefined : any()), apply: () => any() })
  return { createChart: () => any() }
})

import RsiHaPage from './RsiHaPage'

const DATA = {
  enabled: true, capital: 10_000_000, risk_pct: 1, nifty: 25_352.4, rsi: 66.1,
  sides: {
    CE: { phase: null, low: null, high: null, low_t: null, high_t: null, plan: null, symbol: 'NIFTY30DEC2625350CE', rsi: 45.2, ltp: 101.5 },
    PE: { phase: 'wait', low: 40, high: 48, low_t: '2026-12-24 10:51', high_t: '2026-12-24 10:39', symbol: 'NIFTY30DEC2625350PE', rsi: 38.5, ltp: 46.1,
      plan: { entry: 48, stop: 40, risk_pts: 8, target: 57.2, high_t: null, low_t: null } },
  },
  position: null,
  trades: [{ id: 't1', entered: '2026-12-24 11:12:03', exited: '2026-12-24 12:03:10', side: 'PE', symbol: 'NIFTY30DEC2625350PE', entry: 100, lots: 76, qty: 4940,
    level: 25_360, stop: 25_400, target: 25_314, booked: true, why: 'STOP', pnl: 49_335, charges: 900, slippage: 4940, net: 43_495,
    legs: [{ t: '2026-12-24 11:30:00', lots: 53, qty: 3445, exit: 123, why: '1:1.15', nifty: 25_314, pnl: 79_235 },
      { t: '2026-12-24 12:03:10', lots: 23, qty: 1495, exit: 80, why: 'STOP', nifty: 25_400.5, pnl: -29_900 }] }],
  count: 1, wins: 1, gross: 49_335, net: 43_495, charges: 5840,
  log: [{ t: '2026-12-24 10:54:00', msg: '10:51 PUT setup ready' }], notes: [],
  rules: { tf: 3, rsi: 28, oversold: 30, overbought: 70, near: 32, near_ob: 68, rr: 1.15, book_pct: 70, last_entry: '15:00', exit_at: '15:15' },
}
const ok = (body: unknown) => Promise.resolve(new Response(JSON.stringify(body), { status: 200 }))

describe('RSI Reversal · Heikin Ashi (owner, 24 Dec 2026)', () => {
  const calls: { url: string; method: string; body?: string }[] = []
  beforeEach(() => {
    calls.length = 0
    vi.spyOn(globalThis, 'fetch').mockImplementation((u, init) => {
      calls.push({ url: String(u), method: init?.method ?? 'GET', body: init?.body as string | undefined })
      return ok(String(u).includes('/api/rsi-ha/chart') ? { candles: [], rsi: [], lines: [], ltp: 25_352.4 } : String(u).includes('/api/rsi-ha/option') ? { side: 'CE', option: null, candles: [], rsi: [], lines: [], ltp: null } : DATA)
    })
  })
  afterEach(() => vi.restoreAllMocks())

  it('shows its rules, the waiting PUT setup, the history with both exits and its switch', async () => {
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><RsiHaPage /></QueryClientProvider>)
    expect(await screen.findByRole('heading', { name: 'RSI Reversal · Heikin Ashi · NIFTY 3-min · PAPER' })).toBeInTheDocument()
    expect(screen.getByText(/no wicks: every level is the Heikin Ashi body/)).toBeInTheDocument()
    expect(screen.getByText(/READY · BUY the ATM PUT the moment its premium trades above/)).toBeInTheDocument()
    expect(screen.getByText(/53 @ 123 \(1:1.15 \(70%\), 11:30\) · 23 @ 80 \(Stop-loss, 12:03\)/)).toBeInTheDocument()
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/rsi-ha/chart'))).toBe(true))
    fireEvent.click(screen.getByRole('button', { name: 'Switch OFF' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.includes('/api/rsi-ha/settings') && c.body === JSON.stringify({ enabled: false }))).toBe(true))
  })
})
