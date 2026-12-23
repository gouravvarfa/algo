import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { NOTICE_MS, buildOf, watchVersion } from './version'

/** /app/version.json as the server answers it, with the calls the page made. */
function server(first: string) {
  const s = { live: first, fail: false, urls: [] as string[], opts: [] as (RequestInit | undefined)[] }
  vi.stubGlobal('fetch', vi.fn(async (url: string, opts?: RequestInit) => {
    s.urls.push(url); s.opts.push(opts)
    if (s.fail) throw new TypeError('offline')
    return new Response(JSON.stringify({ build: s.live }), { status: 200, headers: { 'Content-Type': 'application/json' } })
  }))
  return s
}
const built = () => { const s = document.createElement('script'); s.type = 'module'; s.setAttribute('src', '/app/assets/index-OLD.js'); document.head.appendChild(s) }

describe('version', () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); document.head.innerHTML = ''; document.body.innerHTML = ''; sessionStorage.clear() })

  it('reads the build a version.json answer names', () => {
    expect(buildOf({ build: '2026-12-23T06:10:00.000Z' })).toBe('2026-12-23T06:10:00.000Z')
    expect(buildOf({ build: null })).toBe('')
    expect(buildOf(null)).toBe('')
  })

  it('asks the never-cached version.json; a newer build shows "Updating…", reloads once and stops asking', async () => {
    built()
    const s = server('B1')
    const reload = vi.fn()
    const stop = watchVersion(1000, reload, 'B1')
    await vi.advanceTimersByTimeAsync(3000)
    expect(reload).not.toHaveBeenCalled()
    expect(s.urls[0]).toMatch(/^\/app\/version\.json\?t=\d+$/)
    expect(s.opts[0]?.cache).toBe('no-store')
    s.live = 'B2'                                          // a deploy
    await vi.advanceTimersByTimeAsync(1000)
    expect(document.querySelector('.app-updating')?.textContent).toBe('Updating…')
    expect(reload).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(NOTICE_MS)
    expect(reload).toHaveBeenCalledTimes(1)
    const asked = s.urls.length
    await vi.advanceTimersByTimeAsync(5000)
    expect(s.urls.length).toBe(asked)                      // no more asking after the decision
    stop()
  })

  it('never reloads twice for the same build (a stale copy cannot make a loop), but a later deploy reloads again', async () => {
    built()
    const s = server('B2')
    sessionStorage.setItem('version.reloaded', 'B2')       // this tab reloaded for B2 and still came back as B1
    const reload = vi.fn()
    const stop = watchVersion(1000, reload, 'B1')
    await vi.advanceTimersByTimeAsync(5000)
    expect(reload).not.toHaveBeenCalled()
    s.live = 'B3'
    await vi.advanceTimersByTimeAsync(1000 + NOTICE_MS)
    expect(reload).toHaveBeenCalledTimes(1)
    stop()
  })

  it('waits while a box is being typed in, and a failed ask is simply asked again', async () => {
    built()
    const s = server('B2')
    const box = document.createElement('input'); document.body.appendChild(box); box.focus()
    const reload = vi.fn()
    const stop = watchVersion(1000, reload, 'B1')
    await vi.advanceTimersByTimeAsync(3000 + NOTICE_MS)
    expect(reload).not.toHaveBeenCalled()                 // typing: no reload under the person's fingers
    box.blur()
    s.fail = true                                          // the server restarting
    await vi.advanceTimersByTimeAsync(2000 + NOTICE_MS)
    expect(reload).not.toHaveBeenCalled()
    s.fail = false
    await vi.advanceTimersByTimeAsync(1000 + NOTICE_MS)
    expect(reload).toHaveBeenCalledTimes(1)
    stop()
  })

  it('asks at once when the window gets the focus back', async () => {
    built()
    const s = server('B1')
    const stop = watchVersion(60_000, vi.fn(), 'B1')
    window.dispatchEvent(new Event('focus'))
    await vi.advanceTimersByTimeAsync(10)
    expect(s.urls.length).toBe(1)
    stop()
  })

  it('does nothing on the dev server (no built bundle) or without a build id', async () => {
    const f = vi.fn(); vi.stubGlobal('fetch', f)
    const a = watchVersion(1000, vi.fn(), 'B1')
    built()
    const b = watchVersion(1000, vi.fn(), '')
    await vi.advanceTimersByTimeAsync(3000)
    expect(f).not.toHaveBeenCalled()
    a(); b()
  })
})
