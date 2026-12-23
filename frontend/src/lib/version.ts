/** The page updates itself after every deploy (owner, 23 Dec 2026, the same way the scanner does it; before, an iPad tab kept yesterday's
 * page after the morning's update and drew the 15-minute chart without its 10 days, and "jo jo naya kiya uska pop dena": the What's new
 * note needs the new page). Every build has its own id (vite.config.ts): compiled into the page and written to /app/version.json, which
 * the server never lets a browser cache (nor the page itself). The open page asks for that file every 15 seconds, on the way back to the
 * tab and when the window gets the focus; when the build there is another one it stops asking, shows "Updating…" and reloads 1.2 s later.
 * Never while a box is being typed in (it asks again next round), and never twice for the same build (a stale copy somewhere can never
 * make a loop); a failed ask is simply asked again next round. Nothing on the dev server (it has no build). */

export const BUILD: string = typeof __BUILD_ID__ === 'string' ? __BUILD_ID__ : ''
export const POLL_MS = 15_000
export const NOTICE_MS = 1_200
const GUARD = 'version.reloaded'                           // the build this tab last reloaded for

/** The build a /app/version.json answer names; '' when it names none. */
export function buildOf(body: unknown): string {
  const b = (body as { build?: unknown } | null)?.build
  return typeof b === 'string' ? b : ''
}

const typing = () => {
  const a = document.activeElement as HTMLElement | null
  return !!a && (a.tagName === 'INPUT' || a.tagName === 'TEXTAREA' || a.tagName === 'SELECT' || a.isContentEditable)
}

function showUpdating() {
  if (document.querySelector('.app-updating')) return
  const d = document.createElement('div')
  d.className = 'app-updating'
  d.setAttribute('role', 'status')
  d.textContent = 'Updating…'
  document.body.appendChild(d)
}

export function watchVersion(intervalMs = POLL_MS, reload: () => void = () => location.reload(), me: string = BUILD): () => void {
  // the dev server serves the source, not a build: nothing to compare
  if (!me || !document.querySelector('script[type="module"][src*="/assets/"]')) return () => {}
  let busy = false, done = false
  const check = async () => {
    if (busy || done || document.hidden) return
    busy = true
    try {
      const res = await fetch(`/app/version.json?t=${Date.now()}`, { cache: 'no-store', credentials: 'same-origin' })
      if (!res.ok) return
      const live = buildOf(await res.json())
      if (!live || live === me || typing()) return
      if (sessionStorage.getItem(GUARD) === live) return   // reloaded once for this build and still got the old page: no loop
      sessionStorage.setItem(GUARD, live)
      done = true
      stop()
      showUpdating()
      window.setTimeout(reload, NOTICE_MS)
    } catch { /* offline, restarting, or not JSON: the next round asks again */ } finally { busy = false }
  }
  const onVisible = () => { if (!document.hidden) void check() }
  const onFocus = () => { void check() }
  const id = window.setInterval(() => void check(), intervalMs)
  const stop = () => {
    window.clearInterval(id)
    document.removeEventListener('visibilitychange', onVisible)
    window.removeEventListener('focus', onFocus)
  }
  document.addEventListener('visibilitychange', onVisible)
  window.addEventListener('focus', onFocus)
  return stop
}
