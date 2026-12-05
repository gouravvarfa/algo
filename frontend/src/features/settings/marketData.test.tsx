import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MarketDataCard, SahiKeyCard } from './MarketDataCard'

const ok = (body: unknown) => Promise.resolve(new Response(JSON.stringify(body), { status: 200 }))
const mount = (el: JSX.Element) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{el}</QueryClientProvider>)

describe('Market data card', () => {
  afterEach(() => vi.restoreAllMocks())

  it('Angel One by default; Sahi cannot be picked before the admin saves a key', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => ok({ source: 'angel', sahi_available: false, sahi_configured: false }))
    mount(<MarketDataCard />)
    expect(await screen.findByText(/the admin has not saved a Sahi API key/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Angel One' })).toHaveClass('on')
    expect(screen.getByRole('button', { name: 'Sahi' })).toBeDisabled()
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
    fireEvent.click(await screen.findByRole('button', { name: 'Sahi' }))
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
    fireEvent.click(await screen.findByRole('button', { name: 'Sahi' }))
    await waitFor(() => expect(f.mock.calls.every(([, i]) => (i?.method ?? 'GET') === 'GET')).toBe(true))
  })
})

describe('Sahi key card (developer)', () => {
  afterEach(() => vi.restoreAllMocks())
  it('shows the masked key and the feed, never a secret field filled in', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => ok({ configured: true, key_id: 'pk_ab…3456', totp: true, engine_running: true, strategies: 2,
      feed: { connected: true, last_tick_age_s: 1.2, subscribed: 3, error: null } }))
    mount(<SahiKeyCard />)
    expect(await screen.findByText(/pk_ab…3456 · TOTP key/)).toBeInTheDocument()
    expect(screen.getByText(/running · 2 strategies/)).toBeInTheDocument()
    expect(screen.getByPlaceholderText(/sahi_sk_/)).toHaveValue('')
    expect(screen.getByRole('button', { name: 'Replace key' })).toBeDisabled()
  })
})
