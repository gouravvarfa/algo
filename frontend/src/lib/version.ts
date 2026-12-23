/** The page reloads itself when a newer version of the app is live (owner, 23 Dec 2026: an iPad tab kept yesterday's page after this
 * morning's update and drew the 15-minute chart without its 10 days, the new server sending them in a field the old page did not read;
 * "jo jo naya kiya uska pop dena": the What's new note needs the new page). The page's own bundle (Vite puts a content hash in its name)
 * is compared with the one the server's page names now: on the way back to the tab and every 2 minutes while it is open. A newer one
 * reloads the page: never while a box is being typed in, and at most once in 10 minutes (a stale copy somewhere can never make a loop). */

/** The module script a page names (its bundle), e.g. /app/assets/index-AbC123.js; '' when it names none. */
export function bundleOf(html: string): string {
  const m = html.match(/<script\b[^>]*\btype="module"[^>]*\bsrc="([^"]+)"/) ?? html.match(/<script\b[^>]*\bsrc="([^"]+)"[^>]*\btype="module"/)
  return m ? m[1] : ''
}

const GUARD = 'version.reloaded'
const typing = () => {
  const a = document.activeElement as HTMLElement | null
  return !!a && (a.tagName === 'INPUT' || a.tagName === 'TEXTAREA' || a.tagName === 'SELECT' || a.isContentEditable)
}

export function watchVersion(intervalMs = 120_000, reload: () => void = () => location.reload()): () => void {
  const me = document.querySelector<HTMLScriptElement>('script[type="module"][src*="/assets/"]')?.getAttribute('src') ?? ''
  if (!me) return () => {}                                 // the dev server: no built bundle to compare
  let busy = false
  const check = async () => {
    if (busy || document.hidden) return
    busy = true
    try {
      const res = await fetch('/app/', { cache: 'no-store', credentials: 'same-origin' })
      if (!res.ok) return
      const live = bundleOf(await res.text())
      if (!live || live === me || typing()) return
      if (Date.now() - Number(sessionStorage.getItem(GUARD) || 0) < 600_000) return
      sessionStorage.setItem(GUARD, String(Date.now()))
      reload()
    } catch { /* offline or restarting: the next round asks again */ } finally { busy = false }
  }
  const onVisible = () => { if (!document.hidden) void check() }
  document.addEventListener('visibilitychange', onVisible)
  const id = window.setInterval(() => void check(), intervalMs)
  return () => { document.removeEventListener('visibilitychange', onVisible); window.clearInterval(id) }
}
