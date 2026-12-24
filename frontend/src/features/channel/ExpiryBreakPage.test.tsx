import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// a chart that takes any call (jsdom has no canvas); the pushed ticks are off
vi.mock('lightweight-charts', () => {
  const any = (): unknown => new Proxy(() => any(), { get: (_t, k) => (k === 'then' ? undefined : any()), apply: () => any() })
  return { createChart: () => any() }
})
vi.mock('../../lib/stream', () => ({ stream: { subscribe: () => () => {}, tick: () => undefined }, useLiveTicks: () => ({ ticks: {}, status: 'off' }), fresh: () => false }))

import ExpiryBreakPage from './ExpiryBreakPage'

const rules = { run_greens: 3, run_points: 60, rr: 1.5, last_break: '14:30', exit_at: '15:15', delta: 0.5, sell_otm: 50, hedge_gap: 300, itm: 100, trail_at: 1.5, trail_gap: 1.5 }
const brk = { t: '2026-12-29 10:42', side: 'CALL', entry: 25760, stop: 25730, target: 25805, upper: 25750, lower: 25731, start: '2026-12-29 10:03', slope: -2 }
const EXP = { book: 'expiry', enabled: true, capital: 10_000_000, risk_pct: 1, lot_size: 65, future: { symbol: 'NIFTY26JAN27FUT', ltp: 25790, token: 'F' },
  lines: [], live_channels: [], signal_log: [], candles15: [], candles15_hist: [], candles3: [], rules, source: 'Angel One', lines_from: 'test',
  speed: { boundaries: 1, last_us: 30, max_us: 40, entries: 1, exp_entries: 1 }, keys: { hist: 'h', trades: 't' }, expiry: { date: '2026-12-29', today: true },
  setups: [
    { t: '2026-12-29 10:00', kind: '1R', run_t: '2026-12-29 09:15', high: 1, low: 0, mirror: false, state: 'CALL entry', sell_state: 'CALL entry', exp_state: 'CALL entry', break: brk },
    { t: '2026-12-29 11:30', kind: '1R', run_t: '2026-12-29 11:00', high: 1, low: 0, mirror: false, state: 'PUT entry', sell_state: 'PUT entry',
      exp_state: 'PUT break against the 1R run: not taken', break: { ...brk, t: '2026-12-29 11:51', side: 'PUT' } }],
  position: { entered: '2026-12-29 10:45:00', kind: '1R', setup: '2026-12-29 10:00', side: 'CALL', fut_entry: 25761, rule_entry: 25760, r_pts: 30, stop: 25775,
    stop0: 25730, be_at: 25805, best: 60, trailing: true, symbol: 'NIFTY29DEC2625700CE', token: 'X1', strike: 25700, atm: 25800, expiry: '2026-12-29',
    entry: 92.5, delta: 0.93, lots: 55, qty: 3575, risk_rs: 99_758, premium_rs: 330_687, ltp: 150, fut: 25790, open_pnl: 205_562 },
  booked: 48_000, net: 45_000, wins: 1, count: 1, log: [{ t: '2026-12-29 10:45:00', msg: 'BUY NIFTY29DEC2625700CE 55 lots' }],
  trades: [{ id: 'e1', entered: '2026-12-23 10:42:00', exited: '2026-12-23 12:42:00', kind: '1G', side: 'PUT', symbol: 'NIFTY23DEC2625900PE', entry: 120, exit: 140,
    fut_entry: 25757.5, fut_exit: 25700, lots: 24, qty: 2_400, why: 'TRAIL STOP', pnl: 48_000, charges: 1_500, slippage: 1_500 }],
  options: { CALL: { symbol: 'NIFTY29DEC2625700CE', token: 'X1', strike: 25700, ltp: 150, held: true, candles: [] },
    PUT: { symbol: 'NIFTY29DEC2625900PE', token: 'X2', strike: 25900, ltp: 110, held: false, candles: [] } } }

const ok = (body: unknown) => Promise.resolve(new Response(JSON.stringify(body), { status: 200 }))

describe('Expiry Break, its own page (owner, 23 Dec 2026: "ek alag algo banao ussi algo application me", "side bar me alag se")', () => {
  const calls: { url: string; method: string; body?: string }[] = []
  beforeEach(() => {
    calls.length = 0
    vi.spyOn(globalThis, 'fetch').mockImplementation((u, init) => {
      calls.push({ url: String(u), method: init?.method ?? 'GET', body: init?.body as string | undefined })
      return ok(EXP)
    })
  })
  afterEach(() => vi.restoreAllMocks())

  it('shows its own rules, the in-the-money options of today, the trailing stop and its own book and switch', async () => {
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ExpiryBreakPage /></QueryClientProvider>)
    expect(await screen.findByRole('heading', { name: /Expiry Break · expiry day only · 100 pts in the money/ })).toBeInTheDocument()
    expect(calls.every((c) => c.url.includes('b=expiry'))).toBe(true)                 // only its own book is asked, no tab fetched ahead
    const steps = (side: 'UP' | 'DOWN') => within(screen.getByRole('list', { name: `Break ${side} steps` })).getAllByRole('listitem').map((li) => li.textContent)
    expect(steps('UP')).toEqual(['1Buy100 pts under the ATM, expires todayCALL 25,700₹150.00'])
    expect(steps('DOWN')).toEqual(['1Buy100 pts over the ATM, expires todayPUT 25,900₹110.00'])
    expect(screen.getByText('Expiry day today: trading')).toBeInTheDocument()
    expect(screen.getByText('no fixed target')).toBeInTheDocument()
    expect(screen.getByText('ITM CALL · 3 MIN')).toBeInTheDocument()
    expect(screen.getByText('ITM PUT · 3 MIN')).toBeInTheDocument()
    expect(screen.getByText('Open trade (paper) · expiry break')).toBeInTheDocument()
    expect(screen.getByText('Stop (future, trailing)')).toBeInTheDocument()
    expect(screen.getByText('+60 pts')).toBeInTheDocument()                           // the best 1-minute close the stop trails behind
    expect(screen.getByText('expires today')).toBeInTheDocument()
    expect(screen.getByText('PUT break against the 1R run: not taken')).toBeInTheDocument()   // its own state for each setup
    expect(screen.getAllByText('₹48,000').length).toBeGreaterThan(0)                  // its own booked P&L
    expect(screen.getByText('TRAIL STOP')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Switch Expiry Break OFF/ }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.body!)).toEqual({ enabled: false, book: 'expiry' })
  })

  it('on another day it says when it trades next', async () => {
    vi.mocked(globalThis.fetch).mockImplementation(() => ok({ ...EXP, expiry: { date: '2026-12-29', today: false }, position: null, setups: [],
      options: { CALL: { ...EXP.options.CALL, held: false }, PUT: EXP.options.PUT } }))
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ExpiryBreakPage /></QueryClientProvider>)
    expect(await screen.findByText('Next expiry 29 Dec: trades only that day')).toBeInTheDocument()
    expect(screen.getAllByText(/expiry 29 Dec, traded on that day/)).toHaveLength(2)
  })
})
