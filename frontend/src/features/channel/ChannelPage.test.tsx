import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// a chart that takes any call (jsdom has no canvas); the pushed ticks are off
vi.mock('lightweight-charts', () => {
  const any = (): unknown => new Proxy(() => any(), { get: (_t, k) => (k === 'then' ? undefined : any()), apply: () => any() })
  return { createChart: () => any() }
})
vi.mock('../../lib/stream', () => ({ stream: { subscribe: () => () => {}, tick: () => undefined }, useLiveTicks: () => ({ ticks: {}, status: 'off' }), fresh: () => false }))

import ChannelPage from './ChannelPage'

const rules = { run_greens: 3, run_points: 60, rr: 2, last_break: '14:30', exit_at: '15:15', delta: 0.5, sell_otm: 50, hedge_gap: 300 }
const base = { enabled: true, capital: 10_000_000, risk_pct: 1, lot_size: 65, future: { symbol: 'NIFTY29DEC26FUT', ltp: 25760, token: 'F' },
  lines: [{ price: 25800, touches: 3 }, { price: 25600, touches: 4 }], setups: [], live_channels: [], signal_log: [], log: [], candles15: [], candles15_hist: [],
  candles3: [], rules, source: 'Angel One', lines_from: 'test', speed: { boundaries: 1, last_us: 30, max_us: 40, entries: 0 }, keys: { hist: 'h', trades: 't' } }
const BUY = { ...base, book: 'buy', position: null, booked: 1_000, net: 900, wins: 1, count: 1,
  trades: [{ id: 'b1', entered: '2026-12-22 10:42:00', exited: '2026-12-22 12:42:00', kind: '1R', side: 'CALL', symbol: 'NIFTY 25700 CE', entry: 120, exit: 121,
    fut_entry: 25757.5, fut_exit: 25870.6, lots: 1, qty: 1_000, why: 'TARGET 1:2', pnl: 1_000, charges: 50, slippage: 50 }],
  options: { CALL: { symbol: 'NIFTY29DEC2625700CE', token: 'C0', strike: 25700, ltp: 120, held: false, candles: [] }, PUT: { symbol: 'NIFTY29DEC2625700PE', token: 'P0', strike: 25700, ltp: 110, held: false, candles: [] } } }
const SELL = { ...base, book: 'sell', booked: 22_750, net: 20_000, wins: 1, count: 1,
  position: { entered: '2026-12-23 10:42:00', kind: '1R', setup: '2026-12-23 10:00', side: 'CALL', type: 'PE', fut_entry: 25757.5, stop: 25700, target: 25870,
    lots: 89, qty: 5785, risk_rs: 99_550, fut: 25760, open_pnl: 5_000, credit: 81.4, margin_rs: 4_237_351, max_loss_rs: 1_264_977,
    sell: { symbol: 'NIFTY 25650 PE', token: 'P1', strike: 25650, entry: 103.1, ltp: 100 }, hedge: { symbol: 'NIFTY 25350 PE', token: 'P2', strike: 25350, entry: 21.7, ltp: 21 } },
  trades: [{ id: 's1', entered: '2026-12-22 10:42:00', exited: '2026-12-22 12:42:00', kind: '1R', side: 'CALL', type: 'PE', symbol: 'NIFTY 25650 PE',
    hedge_symbol: 'NIFTY 25350 PE', entry: 81.4, exit: 77.5, sell_entry: 103.1, sell_exit: 98.0, hedge_entry: 21.7, hedge_exit: 20.5, fut_entry: 25757.5,
    fut_exit: 25870.6, lots: 89, qty: 5785, why: 'TARGET 1:2', pnl: 22_750, charges: 1_500, slippage: 1_250 }],
  options: { CALL: { symbol: 'NIFTY29DEC26C25750', token: 'C1', strike: 25750, ltp: 90, held: false, candles: [], hedge: { symbol: 'NIFTY29DEC26C26050', token: 'C2', strike: 26050, ltp: 13 } },
    PUT: { symbol: 'NIFTY29DEC26P25650', token: 'P1', strike: 25650, ltp: 100, held: true, candles: [], hedge: { symbol: 'NIFTY29DEC26P25350', token: 'P2', strike: 25350, ltp: 21 } } } }

const ok = (body: unknown) => Promise.resolve(new Response(JSON.stringify(body), { status: 200 }))

describe('Channel Break tabs (owner, 23 Dec 2026: "option buying" / "option selling", "dono ke P&L alag alag")', () => {
  const calls: { url: string; method: string; body?: string }[] = []
  beforeEach(() => {
    calls.length = 0
    localStorage.clear()
    vi.spyOn(globalThis, 'fetch').mockImplementation((u, init) => {
      calls.push({ url: String(u), method: init?.method ?? 'GET', body: init?.body as string | undefined })
      return ok(String(u).includes('b=sell') || (init?.body && String(init.body).includes('"sell"')) ? SELL : BUY)
    })
  })
  afterEach(() => vi.restoreAllMocks())

  it('opens on Option Buying with its rules big on top, and Option Selling shows its own rules, legs and P&L', async () => {
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ChannelPage /></QueryClientProvider>)
    expect(await screen.findByRole('heading', { name: /Option Buying · ATM CALL \/ PUT/ })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Option Buying' })).toHaveAttribute('aria-selected', 'true')
    const steps = (side: 'UP' | 'DOWN') => within(screen.getByRole('list', { name: `Break ${side} steps` })).getAllByRole('listitem').map((li) => li.textContent)
    expect(steps('UP')).toEqual(['1Buythe ATMCALL 25,700₹120.00'])                  // as a person reads it: no exchange symbol
    expect(steps('DOWN')).toEqual(['1Buythe ATMPUT 25,700₹110.00'])
    expect(screen.getByText('Expiry 29 Dec')).toBeInTheDocument()
    expect(screen.getAllByText('₹1,000').length).toBeGreaterThan(0)                  // Option Buying's booked P&L
    expect(calls.every((c) => !c.url.includes('b=sell'))).toBe(true)

    fireEvent.click(screen.getByRole('tab', { name: 'Option Selling' }))
    expect(await screen.findByRole('heading', { name: /Option Selling · directional hedge/ })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Option Selling' })).toHaveAttribute('aria-selected', 'true')
    expect(calls.some((c) => c.url.includes('b=sell'))).toBe(true)
    expect(steps('UP')).toEqual(['1Buy hedge300 pts lowerPUT 25,350₹21.00', '2Sell1 strike under the ATMPUT 25,650₹100.00'])   // the hedge first, then the sold one
    expect(steps('DOWN')).toEqual(['1Buy hedge300 pts higherCALL 26,050₹13.00', '2Sell1 strike over the ATMCALL 25,750₹90.00'])
    expect(screen.getByText('1) Buy back the sold option → 2) Sell the hedge')).toBeInTheDocument()
    expect(screen.getByText('HEDGE CALL · 3 MIN')).toBeInTheDocument()                // the hedges' own charts, before any trade
    expect(screen.getByText('HEDGE PUT · 3 MIN')).toBeInTheDocument()
    expect(screen.getAllByText('CALL 26,050')).toHaveLength(2)                     // in the rules and over its own chart
    expect(screen.getByText('1) Hedge bought')).toBeInTheDocument()
    expect(screen.getByText('2) Sold')).toBeInTheDocument()
    expect(screen.getAllByText('₹22,750').length).toBeGreaterThan(0)                 // its own booked P&L, not Option Buying's
    expect(screen.queryByText('₹1,000')).toBeNull()
    expect(localStorage.getItem('channel.book')).toBe('sell')

    fireEvent.click(screen.getByRole('button', { name: /Switch Option Selling OFF/ }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.body!)).toEqual({ enabled: false, book: 'sell' })
  })

  it("draws the channel the trade came from, not only the newest break's (owner, 23 Dec 2026: \"trend channel ke andar hi liya usne\")", async () => {
    const brk = (t: string, start: string) => ({ t, side: 'CALL', entry: 25460, stop: 25387.4, target: 25605.2, upper: 25456.88, lower: 25388.4, start, slope: -4.344 })
    const setups = [
      { t: '2026-12-23 10:00', kind: '1R', run_t: '2026-12-23 09:15', high: 1, low: 0, mirror: false, state: 'CALL entry', sell_state: 'CALL entry', break: brk('2026-12-23 10:42', '2026-12-23 10:03') },
      { t: '2026-12-23 11:00', kind: '1G', run_t: '2026-12-23 10:15', high: 1, low: 0, mirror: true, state: 'not taken: a trade is open', sell_state: 'not taken: a trade is open', break: brk('2026-12-23 11:15', '2026-12-23 10:33') }]
    vi.mocked(globalThis.fetch).mockImplementation((u) => ok(String(u).includes('b=sell') ? { ...SELL, setups } : { ...BUY, setups }))
    localStorage.setItem('channel.book', 'sell')
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ChannelPage /></QueryClientProvider>)
    // the open trade came from the 1R setup at 10:00: its channel (broken at 10:42) is the purple one, the later 1G break is grey
    expect(await screen.findByText(/the trade's channel 1R 10:42 \(purple\), other breaks grey/)).toBeInTheDocument()
  })

  it('after a break shows the One Red armed (entry above its high, stop its low), the entry it gave, and the trailing stop (owner, 23 Dec 2026: "entry 3 minute chart par hogi one red par")', async () => {
    const brk = { t: '2026-12-23 10:00', side: 'CALL', entry: 195, stop: 180, target: 225, upper: 194, lower: 180, start: '2026-12-23 09:30', slope: 0 }
    const setups = [
      { t: '2026-12-23 09:45', kind: '1R', run_t: '2026-12-23 09:15', high: 1, low: 0, mirror: false, state: 'waiting for a One Red', sell_state: 'waiting for a One Red',
        break: brk, one: { t: '2026-12-23 10:06', high: 197, low: 191 } },
      { t: '2026-12-23 11:45', kind: '1G', run_t: '2026-12-23 11:15', high: 1, low: 0, mirror: true, state: 'CALL entry', sell_state: 'CALL entry',
        break: { ...brk, t: '2026-12-23 12:00', start: '2026-12-23 11:30' }, entry: { t: '12:09:15', one: '2026-12-23 12:06', fut: 198, stop: 191 } },
      { t: '2026-12-23 11:30', kind: 'R25950', run_t: '2026-12-23 11:15', high: 1, low: 0, mirror: false, state: 'not taken: a trade is open',      // the same One Red, one trade at a time
        sell_state: 'not taken: a trade is open', break: { ...brk, t: '2026-12-23 12:00', start: '2026-12-23 11:30' }, entry: { t: '12:09:15', one: '2026-12-23 12:06', fut: 198, stop: 191 } }]
    const position = { entered: '2026-12-23 12:09:15', kind: '1G', setup: '2026-12-23 11:45', side: 'CALL', fut_entry: 198, stop: 208.5, target: 212, lots: 2, qty: 130,
      risk_rs: 100_000, fut: 209, open_pnl: 1_000, r_pts: 7, level: 1, symbol: 'NIFTY 25700 CE', token: 'C0', entry: 120, premium_rs: 15_600, ltp: 125 }
    vi.mocked(globalThis.fetch).mockImplementation(() => ok({ ...BUY, rules: { ...rules, first_level: 1.5, nft_points: 1, last_entry: '14:30' }, setups, position }))
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ChannelPage /></QueryClientProvider>)
    expect(await screen.findByText(/1R 09:45: One Red 10:06 armed: BUY CALL on the tick the next candle crosses 197, stop 191/)).toBeInTheDocument()
    expect(screen.getByText('One Red 10:06: in above 197 · stop 191')).toBeInTheDocument()                  // the setups table
    expect(screen.getByText('One Red 12:06 → in 12:09:15 @ 198 · stop 191')).toBeInTheDocument()
    expect(screen.getByText('One Red 12:06 crossed 12:09:15 @ 198 (not taken)')).toBeInTheDocument()       // its twin, not traded
    expect(screen.getByText('Stop (future), locked at 1:1.5')).toBeInTheDocument()                          // the stop has trailed once
    expect(screen.getByText('Next level (the stop moves there) 1:2 (future)')).toBeInTheDocument()
    expect(screen.getByText(/at 1:1\.5 the stop moves to 1:1\.5, then 1:2, 1:3/)).toBeInTheDocument()        // the rules card
  })
})
