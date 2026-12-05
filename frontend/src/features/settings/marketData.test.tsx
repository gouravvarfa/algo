import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import SahiPage from '../developer/SahiPage'
import { DataSourceSwitch } from './dataSource'
import { MarketDataCard, SahiKeyCard } from './MarketDataCard'

const ok = (body: unknown) => Promise.resolve(new Response(JSON.stringify(body), { status: 200 }))
const mount = (el: JSX.Element) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{el}</QueryClientProvider>)

describe('Market data card', () => {
  afterEach(() => vi.restoreAllMocks())

  it('Angel One by default; Sahi cannot be picked before the admin saves a key', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => ok({ source: 'angel', sahi_available: false, sahi_configured: false }))
    mount(<MarketDataCard />)
    expect(await screen.findByText('Not set up')).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Angel One' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByRole('radio', { name: 'Sahi' })).toBeDisabled()
  })

  it('switching to Sahi asks first, then shows what moved and what stayed on Angel One', async () => {
    const calls: { url: string; method: string; body?: string }[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation((u, init) => {
      calls.push({ url: String(u), method: init?.method ?? 'GET', body: init?.body as string | undefined })
      return init?.method === 'PUT'
        ? ok({ source: 'sahi', moved: [{ symbol: 'RELIANCE' }], kept: [{ symbol: 'GOLDTEN', why: 'MCX stays on Angel One' }] })
        : ok({ source: 'angel', sahi_available: true, sahi_configured: true })
    })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    mount(<MarketDataCard />)
    fireEvent.click(await screen.findByRole('radio', { name: 'Sahi' }))
    expect(await screen.findByText(/Moved: RELIANCE/)).toBeInTheDocument()
    expect(screen.getByText(/GOLDTEN \(MCX stays on Angel One\)/)).toBeInTheDocument()
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.url).toContain('/api/me/data-source')
    expect(JSON.parse(put.body!)).toEqual({ source: 'sahi' })
  })

  it('nothing is sent when the person cancels the question', async () => {
    const f = vi.spyOn(globalThis, 'fetch').mockImplementation(() => ok({ source: 'angel', sahi_available: true, sahi_configured: true }))
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    mount(<MarketDataCard />)
    fireEvent.click(await screen.findByRole('radio', { name: 'Sahi' }))
    await waitFor(() => expect(f.mock.calls.every(([, i]) => (i?.method ?? 'GET') === 'GET')).toBe(true))
  })
})

describe('Sahi key card (developer)', () => {
  afterEach(() => vi.restoreAllMocks())
  it('shows the masked key and the feed, never a secret field filled in', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => ok({ configured: true, key_id: 'pk_ab…3456', totp: true, engine_running: true, strategies: 2,
      feed: { connected: true, last_tick_age_s: 1.2, subscribed: 3, error: null } }))
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter><SahiKeyCard /></MemoryRouter></QueryClientProvider>)
    expect(await screen.findByText(/pk_ab…3456 · TOTP/)).toBeInTheDocument()
    expect(screen.getByText(/running · 2 strategies/)).toBeInTheDocument()
    expect(screen.getByText('Connected')).toBeInTheDocument()
    expect(screen.queryByPlaceholderText(/sahi_sk_/)).toBeNull()                       // a saved key: the form stays closed
    fireEvent.click(screen.getByRole('button', { name: 'Replace key' }))
    expect(screen.getByPlaceholderText(/sahi_sk_/)).toHaveValue('')
    expect(screen.getByRole('button', { name: 'Check and replace' })).toBeDisabled()     // nothing typed yet
  })
})

describe('Top-bar market data switch', () => {
  afterEach(() => vi.restoreAllMocks())

  it('shows both sources; Sahi is greyed out until the admin saves a key', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => ok({ source: 'angel', sahi_available: false, sahi_configured: false }))
    mount(<DataSourceSwitch />)
    const sahi = await screen.findByRole('button', { name: 'Sahi' })
    expect(sahi).toBeDisabled()
    expect(sahi.querySelector('svg')).not.toBeNull()                                   // the Sahi mark is on the button
    expect(screen.getByRole('button', { name: 'Angel One' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('switches only after the question is answered yes, then shows Sahi as the source', async () => {
    let source = 'angel'
    const puts: string[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation((_u, init) => {
      if (init?.method === 'PUT') { puts.push(String(init.body)); source = 'sahi'; return ok({ source: 'sahi', moved: [], kept: [] }) }
      return ok({ source, sahi_available: true, sahi_configured: true })
    })
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    mount(<DataSourceSwitch />)
    const sahi = await screen.findByRole('button', { name: /Sahi/ })
    fireEvent.click(sahi)
    expect(puts).toEqual([])                                                          // said no: nothing sent
    fireEvent.click(sahi)
    await waitFor(() => expect(puts).toEqual([JSON.stringify({ source: 'sahi' })]))
    await waitFor(() => expect(screen.getByRole('button', { name: /Sahi/ })).toHaveAttribute('aria-pressed', 'true'))
    expect(confirm).toHaveBeenCalledTimes(2)
    fireEvent.click(screen.getByRole('button', { name: /Sahi/ }))                       // already on Sahi: no question, nothing sent
    expect(confirm).toHaveBeenCalledTimes(2)
  })
})

describe('Developer: Sahi page', () => {
  afterEach(() => vi.restoreAllMocks())
  it('shows key, stream, endpoints, people and strategies', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => ok({
      key: { configured: true, key_id: 'pk_dc…og1g', totp: true, connected_at: '2026-12-05T05:13:24Z' }, engine_running: true,
      api: { mints_24h: 2, mint_limit: 100, last_mint_at: Date.now() / 1000 - 30, token_expires_at: Date.now() / 1000 + 7200, calls: 12, last_error: null,
        groups: [{ group: 'candles', calls: 10, errors: 1, rate_limited: 1, last_at: Date.now() / 1000, last_ms: 180, max_ms: 900, last_error: 'Sahi: HTTP 429', last_error_at: Date.now() / 1000 }] },
      feed: { connected: true, last_tick_age_s: 0.4, reconnects: 0, subscribed: 21, error: null },
      strategies: [{ id: 'x', symbol: 'BANKNIFTY', type: 'FUTURE', timeframe: '1D', trading_symbol: 'BANKNIFTY29DEC26F', token: 'S2026364', owner: 'gaurav', ltp: 64606.6,
        updated_at: '2026-12-05 11:00', candles: 45, latest_top: 64585.6, latest_bottom: 63563.2, position: null, error: null }],
      users: [{ username: 'gaurav', strategies: 1 }], scrip_master: { rows: 40210, day: '2026-12-05' },
    }))
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter><SahiPage /></MemoryRouter></QueryClientProvider>)
    expect(await screen.findByText(/pk_dc…og1g · TOTP/)).toBeInTheDocument()
    expect(screen.getByText('ERRORS')).toBeInTheDocument()                              // one candle call failed: not shown as all-good
    expect(screen.getByText('CONNECTED')).toBeInTheDocument()
    expect(screen.getByText(/2 \/ 100/)).toBeInTheDocument()
    expect(screen.getByText('Candles (history)')).toBeInTheDocument()
    expect(screen.getByText('BANKNIFTY29DEC26F')).toBeInTheDocument()
    expect(screen.getByText(/40,210 rows/)).toBeInTheDocument()
  })
})
