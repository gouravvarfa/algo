import { afterEach, describe, expect, it, vi } from 'vitest'
import { bundleOf, watchVersion } from './version'

const page = (src: string) => `<!doctype html><html><head><script type="module" crossorigin src="${src}"></script><link rel="stylesheet" href="/app/assets/index-x.css"></head><body><div id="root"></div></body></html>`

describe('version', () => {
  afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers(); document.head.innerHTML = ''; sessionStorage.clear() })

  it('reads the bundle a page names', () => {
    expect(bundleOf(page('/app/assets/index-AbC123.js'))).toBe('/app/assets/index-AbC123.js')
    expect(bundleOf('<script src="/app/assets/index-Q.js" type="module"></script>')).toBe('/app/assets/index-Q.js')
    expect(bundleOf('<html></html>')).toBe('')
  })

  it('reloads once when the server names a newer bundle, never for the same one, never in a loop', async () => {
    vi.useFakeTimers()
    const s = document.createElement('script'); s.type = 'module'; s.setAttribute('src', '/app/assets/index-OLD.js'); document.head.appendChild(s)
    let live = '/app/assets/index-OLD.js'
    vi.stubGlobal('fetch', vi.fn(async () => new Response(page(live), { status: 200 })))
    const reload = vi.fn()
    const stop = watchVersion(1000, reload)
    await vi.advanceTimersByTimeAsync(3000)
    expect(reload).not.toHaveBeenCalled()
    live = '/app/assets/index-NEW.js'
    await vi.advanceTimersByTimeAsync(1000)
    expect(reload).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(5000)                // still the old page (a stale copy): no second reload within 10 minutes
    expect(reload).toHaveBeenCalledTimes(1)
    stop()
  })

  it('does nothing on the dev server (no built bundle)', async () => {
    vi.useFakeTimers()
    const f = vi.fn(); vi.stubGlobal('fetch', f)
    const stop = watchVersion(1000, vi.fn())
    await vi.advanceTimersByTimeAsync(3000)
    expect(f).not.toHaveBeenCalled()
    stop()
  })
})
