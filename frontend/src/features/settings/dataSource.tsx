import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { get, put } from '../../lib/api'
import { AngelMark } from './BrokerCard'

export type SourceName = 'angel' | 'sahi'
export interface Source { source: SourceName; sahi_available: boolean; sahi_configured: boolean; sahi_trading?: boolean }
export interface Switch { source: string; moved: { symbol: string }[]; kept: { symbol: string; why: string }[] }

/** Sahi's mark (three magenta waves on a light tile), drawn here so no image has to be fetched. */
export function SahiLogo({ size = 16, title = 'Sahi', decorative = false }: { size?: number; title?: string; decorative?: boolean }) {
  const a11y = decorative ? { 'aria-hidden': true } : { role: 'img', 'aria-label': title }
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" {...a11y} style={{ flex: 'none', verticalAlign: 'middle' }}>
      <rect width="32" height="32" rx="7" fill="#fff" stroke="#ececf1" />
      <g fill="#b5157f">
        <path d="M10 7.5h14.5c-1 2.2-2.4 3.4-4.4 3.4H7.6C8.3 9 9 7.5 10 7.5Z" />
        <path d="M8.6 14.2h14.5c-1 2.2-2.4 3.4-4.4 3.4H6.2c.7-1.9 1.4-3.4 2.4-3.4Z" />
        <path d="M7.2 20.9h14.5c-1 2.2-2.4 3.4-4.4 3.4H4.8c.7-1.9 1.4-3.4 2.4-3.4Z" />
      </g>
    </svg>
  )
}

export const sourceLabel = (s: string | undefined) => (s === 'sahi' ? 'Sahi' : 'Angel One')

const CONFIRM: Record<SourceName, string> = {
  sahi: 'Switch your charts and paper strategies to Sahi market data?\n\nYour NSE / F&O strategies move to Sahi and their paper history is worked out again from Sahi candles. Gold / silver stay on Angel One. REAL orders on Sahi go to your own Sahi account and need your own Sahi trading key (Settings).',
  angel: 'Switch your charts and paper strategies back to Angel One market data?\n\nYour strategies move back and their paper history is worked out again from Angel One candles.',
}

/** The person's market-data source and the switch, shared by the top bar and Settings (one query, one confirmation text). */
export function useDataSource(onDone?: (r: Switch) => void, onError?: (e: unknown) => void) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['data-source'], queryFn: () => get<Source>('/api/me/data-source'), staleTime: 30_000, retry: false })
  const sw = useMutation({
    mutationFn: (source: SourceName) => put<Switch>('/api/me/data-source', { source }),
    onSuccess: (r) => {
      onDone?.(r)
      void qc.invalidateQueries()                     // charts, strategies, positions: everything now comes from the other source
    },
    onError: (e) => onError?.(e),
  })
  const s = q.data
  const choose = (v: SourceName) => {
    if (!s || v === s.source || sw.isPending) return false
    if (v === 'sahi' && !s.sahi_available) return false
    if (!window.confirm(CONFIRM[v])) return false
    sw.mutate(v)
    return true
  }
  return { q, s, sw, choose }
}

/** Top bar: which market data the person's charts and paper strategies use, switchable in place (same rules and question as Settings). */
export function DataSourceSwitch() {
  const { s, sw, choose } = useDataSource(undefined, (e) => window.alert(e instanceof Error ? e.message : 'The switch did not work'))
  if (!s) return null
  const sahiOff = !s.sahi_available && s.source !== 'sahi'
  return (
    <span className="seg dssw" title="Market data for your charts and paper strategies. Gold / silver always use Angel One; REAL on Sahi needs your own Sahi trading key.">
      <button className={s.source === 'angel' ? 'on' : ''} disabled={sw.isPending} onClick={() => choose('angel')} aria-pressed={s.source === 'angel'}><AngelMark size={15} decorative /> Angel One</button>
      <button className={s.source === 'sahi' ? 'on' : ''} disabled={sw.isPending || sahiOff} onClick={() => choose('sahi')} aria-pressed={s.source === 'sahi'}
        title={sahiOff ? 'Sahi is not set up yet (the admin saves the Sahi key in Settings).' : 'Use Sahi market data'}>
        <SahiLogo size={15} decorative /> Sahi
      </button>
      {sw.isPending && <span className="dssw-wait" aria-live="polite">moving…</span>}
    </span>
  )
}
