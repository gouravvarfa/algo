import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ChangeEvent } from 'react'
import { del, get, put } from '../../lib/api'

interface Source { source: 'angel' | 'sahi'; sahi_available: boolean; sahi_configured: boolean }
interface Switch { source: string; moved: { symbol: string }[]; kept: { symbol: string; why: string }[] }
interface SahiStatus { configured: boolean; key_id?: string; totp?: boolean; connected_at?: string | null; engine_running?: boolean
  feed?: { connected: boolean; last_tick_age_s: number | null; subscribed: number; error: string | null }; strategies?: number }

const msg = (e: unknown) => (e instanceof Error ? e.message : 'Something went wrong')

/** Where this person's charts, live prices and paper strategies get their market data: Angel One (default) or Sahi.
 * Real orders always follow Angel One data, so Sahi is paper only. Gold / silver (MCX) stay on Angel One: Sahi has no MCX live feed. */
export function MarketDataCard() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['data-source'], queryFn: () => get<Source>('/api/me/data-source') })
  const [err, setErr] = useState('')
  const [done, setDone] = useState<Switch | null>(null)
  const sw = useMutation({
    mutationFn: (source: string) => put<Switch>('/api/me/data-source', { source }),
    onMutate: () => { setErr(''); setDone(null) },
    onSuccess: (r) => { setDone(r); qc.invalidateQueries({ queryKey: ['data-source'] }); qc.invalidateQueries({ queryKey: ['overview'] }) },
    onError: (e) => setErr(msg(e)),
  })
  const s = q.data
  const choose = (v: 'angel' | 'sahi') => {
    if (!s || v === s.source || sw.isPending) return
    const text = v === 'sahi'
      ? 'Switch your market data to Sahi?\n\nYour NSE / F&O strategies move to Sahi data and their paper history is worked out again from Sahi candles. Gold / silver stay on Angel One. Real orders are not possible while you are on Sahi.'
      : 'Switch your market data back to Angel One?\n\nYour strategies move back and their paper history is worked out again from Angel One candles.'
    if (window.confirm(text)) sw.mutate(v)
  }
  return (
    <div className="card">
      <div className="card-head" style={{ alignItems: 'center' }}><h2>Market data</h2><span className="spacer" />
        {s && <span className="seg">
          <button className={s.source === 'angel' ? 'on' : ''} disabled={sw.isPending} onClick={() => choose('angel')}>Angel One</button>
          <button className={s.source === 'sahi' ? 'on' : ''} disabled={sw.isPending || (!s.sahi_available && s.source !== 'sahi')}
            title={s.sahi_available ? '' : 'Sahi is not set up yet: the admin has to save a Sahi API key first.'} onClick={() => choose('sahi')}>Sahi</button>
        </span>}
      </div>
      {q.isLoading ? <div className="skeleton" style={{ height: 40 }} /> : s && (
        <>
          <p className="sub">Your charts, live prices and paper strategies use <b>{s.source === 'sahi' ? 'Sahi' : 'Angel One'}</b> market data.
            {' '}Gold and silver (MCX) always use Angel One, because Sahi has no MCX live feed. Real orders follow Angel One data only, so REAL needs Angel One here.</p>
          {!s.sahi_available && <p className="sub" style={{ marginTop: 6 }}>Sahi is not available yet: {s.sahi_configured ? 'its engine is starting.' : 'the admin has not saved a Sahi API key.'}</p>}
        </>
      )}
      {sw.isPending && <p className="sub" style={{ marginTop: 6 }}>Moving your strategies… this can take a minute while the history is loaded.</p>}
      {done && (
        <div className="alert ok" style={{ marginTop: 8 }}>
          Now on {done.source === 'sahi' ? 'Sahi' : 'Angel One'}. {done.moved.length ? `Moved: ${done.moved.map((m) => m.symbol).join(', ')}.` : 'No strategy needed moving.'}
          {done.kept.length > 0 && <> Stayed: {done.kept.map((k) => `${k.symbol} (${k.why})`).join('; ')}.</>}
        </div>
      )}
      {err && <div className="alert" role="alert" style={{ marginTop: 8 }}>{err}</div>}
    </div>
  )
}

/** The developer's Sahi API key for the whole server (like the Angel One data account). Checked with a real Sahi login before it is saved;
 * the secret and the TOTP setup key are never shown again. */
export function SahiKeyCard() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['admin-sahi'], queryFn: () => get<SahiStatus>('/api/admin/sahi'), refetchInterval: 15_000 })
  const [f, setF] = useState({ key_id: '', secret: '', totp_secret: '' })
  const [err, setErr] = useState('')
  const [ok, setOk] = useState('')
  const refresh = () => { qc.invalidateQueries({ queryKey: ['admin-sahi'] }); qc.invalidateQueries({ queryKey: ['data-source'] }) }
  const save = useMutation({
    mutationFn: () => put<SahiStatus>('/api/admin/sahi', { key_id: f.key_id.trim(), secret: f.secret.trim(), totp_secret: f.totp_secret.trim() || null }),
    onMutate: () => { setErr(''); setOk('') },
    onSuccess: () => { setF({ key_id: '', secret: '', totp_secret: '' }); setOk('✓ Sahi accepted the key. It is saved and the Sahi engine is running.'); refresh() },
    onError: (e) => setErr(msg(e)),
  })
  const remove = useMutation({
    mutationFn: () => del<{ users_moved_back: unknown[] }>('/api/admin/sahi'),
    onSuccess: (r) => { setOk(`Key removed. ${r.users_moved_back.length} account(s) moved back to Angel One.`); refresh() },
    onError: (e) => setErr(msg(e)),
  })
  const s = q.data
  const set = (k: keyof typeof f) => (e: ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value })
  return (
    <div className="card">
      <div className="card-head"><h2>Sahi data key (admin)</h2></div>
      <p className="sub">One Sahi API key serves market data to everybody who picks Sahi. In the Sahi web app: profile → API Dashboard → Create API key,
        type <b>TOTP</b> (so the server can log in every day by itself), scope <b>marketdata.read</b>. No order rights are needed or asked for.</p>
      {s?.configured && (
        <dl className="kv" style={{ marginTop: 8 }}>
          <dt>Key</dt><dd>{s.key_id} · {s.totp ? 'TOTP key' : 'Regular key (approve it in Sahi every day)'}</dd>
          <dt>Engine</dt><dd>{s.engine_running ? `running · ${s.strategies ?? 0} strategies` : 'not running'}</dd>
          {s.feed && <><dt>Live feed</dt><dd>{s.feed.connected ? 'connected' : 'not connected'} · {s.feed.subscribed} instruments
            {s.feed.last_tick_age_s != null && ` · last tick ${s.feed.last_tick_age_s}s ago`}{s.feed.error && ` · ${s.feed.error}`}</dd></>}
        </dl>
      )}
      <div style={{ display: 'grid', gap: 8, marginTop: 10, maxWidth: 460 }}>
        {([['key_id', 'Key ID', 'text', 'pk_…'], ['secret', 'Secret', 'password', 'sahi_sk_… (shown once in Sahi)'],
          ['totp_secret', 'TOTP setup key', 'password', 'letters shown next to the QR code (TOTP key only)']] as const).map(([k, label, typ, ph]) => (
          <label key={k} style={{ display: 'grid', gap: 4, fontSize: 13, fontWeight: 600 }}>{label}
            <input type={typ} value={f[k]} onChange={set(k)} placeholder={ph} autoComplete="off" />
          </label>
        ))}
        <div className="row" style={{ gap: 8 }}>
          <button className="btn primary" disabled={!f.key_id || !f.secret || save.isPending} onClick={() => save.mutate()}>{save.isPending ? 'Checking with Sahi…' : s?.configured ? 'Replace key' : 'Save and test'}</button>
          {s?.configured && <button className="btn danger" disabled={remove.isPending}
            onClick={() => { if (window.confirm('Remove the Sahi key? Everybody on Sahi goes back to Angel One.')) remove.mutate() }}>Remove</button>}
        </div>
      </div>
      {ok && <div className="alert ok" style={{ marginTop: 8 }}>{ok}</div>}
      {err && <div className="alert" role="alert" style={{ marginTop: 8 }}>{err}</div>}
    </div>
  )
}
