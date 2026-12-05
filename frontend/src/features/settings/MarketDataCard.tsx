import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ChangeEvent } from 'react'
import { Link } from 'react-router-dom'
import { del, get, put } from '../../lib/api'
import { AngelMark } from './BrokerCard'
import { SahiLogo, sourceLabel, useDataSource, type Switch } from './dataSource'

interface SahiStatus { configured: boolean; key_id?: string; totp?: boolean; connected_at?: string | null; engine_running?: boolean
  feed?: { connected: boolean; last_tick_age_s: number | null; subscribed: number; error: string | null }; strategies?: number }

const msg = (e: unknown) => (e instanceof Error ? e.message : 'Something went wrong')

/** Where this person's charts, live prices and paper strategies get their market data: Angel One (default) or Sahi.
 * REAL on Sahi goes to the person's own Sahi account (their Sahi trading key). Gold / silver (MCX) stay on Angel One: Sahi has no MCX live feed. */
export function MarketDataCard() {
  const [err, setErr] = useState('')
  const [done, setDone] = useState<Switch | null>(null)
  const { q, s, sw, choose } = useDataSource((r) => setDone(r), (e) => setErr(msg(e)))
  const pick = (v: 'angel' | 'sahi') => { setErr(''); setDone(null); choose(v) }
  const sahiOff = !!s && !s.sahi_available && s.source !== 'sahi'
  const chip = (on: boolean, off?: string) => on ? <span className="chip ok">In use</span> : off ? <span className="chip muted">{off}</span> : <span className="chip">Available</span>
  return (
    <div className="card">
      <div className="card-head"><h2>Market data source</h2><span className="spacer" />{s && <span className="sub">now: <b>{sourceLabel(s.source)}</b></span>}</div>
      <p className="sub">Where your charts, the market bar and your paper strategies get their prices. Switching moves your strategies and works their history out again from the new source. You can also switch from the top bar.</p>
      {q.isLoading ? <div className="skeleton" style={{ height: 120, marginTop: 12 }} /> : s && (
        <div className="provider-grid" role="radiogroup" aria-label="Market data source">
          <button type="button" role="radio" aria-checked={s.source === 'angel'} aria-label="Angel One" className={'provider' + (s.source === 'angel' ? ' active' : '')}
            disabled={sw.isPending} onClick={() => pick('angel')}>
            <span className="provider-head"><AngelMark size={30} decorative /><span className="provider-name">Angel One<small>Default</small></span><span className="spacer" />{chip(s.source === 'angel')}</span>
            <ul className="provider-list"><li>NSE, F&amp;O and MCX (gold, silver)</li><li>Real orders in your Angel One account</li></ul>
          </button>
          <button type="button" role="radio" aria-checked={s.source === 'sahi'} aria-label="Sahi" className={'provider' + (s.source === 'sahi' ? ' active' : '')}
            disabled={sw.isPending || sahiOff} onClick={() => pick('sahi')} title={sahiOff ? 'The admin has to save a Sahi API key first.' : undefined}>
            <span className="provider-head"><SahiLogo size={30} decorative /><span className="provider-name">Sahi<small>Paper only</small></span><span className="spacer" />{chip(s.source === 'sahi', sahiOff ? (s.sahi_configured ? 'Starting' : 'Not set up') : undefined)}</span>
            <ul className="provider-list"><li>NSE and F&amp;O charts, market bar, paper strategies</li><li>Real orders with your own Sahi trading key</li><li>Gold / silver stay on Angel One</li></ul>
          </button>
        </div>
      )}
      <ul className="provider-notes">
        <li>REAL follows your market data: on Sahi, orders go to your own Sahi account (save your Sahi trading key below); switch to PAPER before changing the market data.</li>
        <li>Sahi lists only running futures contracts, so a Sahi futures chart starts at that contract's first day.</li>
      </ul>
      {sw.isPending && <div className="alert warn" style={{ marginTop: 10 }}>Moving your strategies… this can take a minute while their history is loaded.</div>}
      {done && (
        <div className="alert ok" style={{ marginTop: 10 }}>
          Now on {sourceLabel(done.source)}. {done.moved.length ? `Moved: ${done.moved.map((m) => m.symbol).join(', ')}.` : 'No strategy needed moving.'}
          {done.kept.length > 0 && <> Stayed: {done.kept.map((k) => `${k.symbol} (${k.why})`).join('; ')}.</>}
        </div>
      )}
      {err && <div className="alert" role="alert" style={{ marginTop: 10 }}>{err}</div>}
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
  const [open, setOpen] = useState(false)
  const refresh = () => { qc.invalidateQueries({ queryKey: ['admin-sahi'] }); qc.invalidateQueries({ queryKey: ['data-source'] }) }
  const save = useMutation({
    mutationFn: () => put<SahiStatus>('/api/admin/sahi', { key_id: f.key_id.trim(), secret: f.secret.trim(), totp_secret: f.totp_secret.trim() || null }),
    onMutate: () => { setErr(''); setOk('') },
    onSuccess: () => { setF({ key_id: '', secret: '', totp_secret: '' }); setOpen(false); setOk('✓ Sahi accepted the key. It is saved and the Sahi engine is running.'); refresh() },
    onError: (e) => setErr(msg(e)),
  })
  const remove = useMutation({
    mutationFn: () => del<{ users_moved_back: unknown[] }>('/api/admin/sahi'),
    onSuccess: (r) => { setOk(`Key removed. ${r.users_moved_back.length} account(s) moved back to Angel One.`); refresh() },
    onError: (e) => setErr(msg(e)),
  })
  const s = q.data
  const set = (k: keyof typeof f) => (e: ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value })
  const showForm = !s?.configured || open
  const live = !!s?.engine_running && !!s?.feed?.connected
  return (
    <div className="card">
      <div className="card-head" style={{ alignItems: 'center', gap: 10 }}><SahiLogo size={32} decorative /><h2>Sahi API key</h2><span className="chip muted">Admin</span><span className="spacer" />
        {s && <span className={'chip ' + (!s.configured ? 'warn' : live ? 'ok' : 'bad')}>{!s.configured ? 'Not set up' : live ? 'Connected' : s.engine_running ? 'Stream down' : 'Stopped'}</span>}</div>
      <p className="sub">One Sahi key serves market data to everybody who picks Sahi. It reads market data only: no orders, no account details.</p>
      {s?.configured && (
        <dl className="kv" style={{ margin: '10px 0 4px' }}>
          <dt>Key</dt><dd>{s.key_id} · {s.totp ? 'TOTP (logs in by itself every day)' : 'Regular (approve it in Sahi every day)'}</dd>
          <dt>Engine</dt><dd>{s.engine_running ? `running · ${s.strategies ?? 0} strategies` : 'not running'}</dd>
          {s.feed && <><dt>Live stream</dt><dd>{s.feed.connected ? 'connected' : 'not connected'} · {s.feed.subscribed} instruments
            {s.feed.last_tick_age_s != null && ` · last tick ${s.feed.last_tick_age_s}s ago`}{s.feed.error && ` · ${s.feed.error}`}</dd></>}
          {s.connected_at && <><dt>Saved</dt><dd>{new Date(s.connected_at).toLocaleString('en-IN')}</dd></>}
        </dl>
      )}
      {s?.configured && !open && (
        <div className="row" style={{ gap: 8, marginTop: 8, flexWrap: 'wrap' }}>
          <button className="btn" onClick={() => { setOpen(true); setOk(''); setErr('') }}>Replace key</button>
          <button className="btn danger" disabled={remove.isPending}
            onClick={() => { if (window.confirm('Remove the Sahi key? Everybody on Sahi goes back to Angel One.')) remove.mutate() }}>Remove key</button>
          <Link className="btn" to="/dev/sahi">Details in developer panel</Link>
        </div>
      )}
      {showForm && (
        <div className="keyform">
          <ol className="keysteps">
            <li>Sahi web app → profile → <b>API Dashboard</b> → <b>Create API key</b>.</li>
            <li>Type <b>TOTP</b> (the server then logs in every day by itself), scope <b>marketdata.read</b>.</li>
            <li>Copy the three values below. Never paste them in a chat or a message.</li>
          </ol>
          <div className="keygrid">
            {([['key_id', 'Key ID', 'text', 'pk_…'], ['secret', 'Secret', 'password', 'sahi_sk_… (shown once in Sahi)'],
              ['totp_secret', 'TOTP setup key', 'password', 'letters next to the QR code']] as const).map(([k, label, typ, ph]) => (
              <label key={k}>{label}<input type={typ} value={f[k]} onChange={set(k)} placeholder={ph} autoComplete="off" spellCheck={false} /></label>
            ))}
          </div>
          <div className="row" style={{ gap: 8, marginTop: 10 }}>
            <button className="btn primary" disabled={!f.key_id || !f.secret || save.isPending} onClick={() => save.mutate()}>{save.isPending ? 'Checking with Sahi…' : s?.configured ? 'Check and replace' : 'Save and test'}</button>
            {s?.configured && <button className="btn" onClick={() => { setOpen(false); setF({ key_id: '', secret: '', totp_secret: '' }) }}>Cancel</button>}
            <span className="sub">Sahi is asked first; a key it refuses is not saved. The secret is never shown again.</span>
          </div>
        </div>
      )}
      {ok && <div className="alert ok" style={{ marginTop: 10 }}>{ok}</div>}
      {err && <div className="alert" role="alert" style={{ marginTop: 10 }}>{err}</div>}
    </div>
  )
}

interface MyKey { configured: boolean; key_id?: string; totp?: boolean; status?: string; status_message?: string | null; updated_at?: number }

/** A person's OWN Sahi API key, for REAL Top-Bottom orders in their own Sahi account (owner, 5 Dec 2026). Charts and paper on Sahi need nothing
 * from the person (one admin key serves everybody); this key only unlocks REAL on Sahi. Checked with a real Sahi login and a funds read before it is saved. */
export function SahiTradingKeyCard() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['my-sahi-key'], queryFn: () => get<MyKey>('/api/me/sahi-key'), retry: false })
  const [f, setF] = useState({ key_id: '', secret: '', totp_secret: '' })
  const [err, setErr] = useState('')
  const [ok, setOk] = useState('')
  const [open, setOpen] = useState(false)
  const refresh = () => { for (const k of ['my-sahi-key', 'data-source', 'broker-instruments', 'broker']) void qc.invalidateQueries({ queryKey: [k] }) }
  const save = useMutation({
    mutationFn: () => put<MyKey>('/api/me/sahi-key', { key_id: f.key_id.trim(), secret: f.secret.trim(), totp_secret: f.totp_secret.trim() || null }),
    onMutate: () => { setErr(''); setOk('') },
    onSuccess: () => { setF({ key_id: '', secret: '', totp_secret: '' }); setOpen(false); setOk('✓ Sahi accepted your key and read your funds with it. REAL can now be turned on while you are on Sahi.'); refresh() },
    onError: (e) => setErr(msg(e)),
  })
  const remove = useMutation({
    mutationFn: () => del<MyKey>('/api/me/sahi-key'),
    onSuccess: () => { setOk('Your Sahi key is removed. On Sahi you are on charts and paper only.'); refresh() },
    onError: (e) => setErr(msg(e)),
  })
  const s = q.data
  const set = (k: keyof typeof f) => (e: ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value })
  const showForm = (s && !s.configured) || open
  return (
    <div className="card">
      <div className="card-head" style={{ alignItems: 'center', gap: 10 }}><SahiLogo size={32} decorative /><h2>Sahi trading key</h2><span className="chip muted">Your account</span><span className="spacer" />
        {s && <span className={'chip ' + (s.configured && s.status === 'connected' ? 'ok' : 'warn')}>{s.configured ? (s.status === 'connected' ? 'Connected' : 'Check failed') : 'Charts only'}</span>}</div>
      <p className="sub">Sahi charts and paper strategies work without this. Your own key lets the Top-Bottom algo place <b>REAL</b> orders in <b>your Sahi account</b> while
        your market data is Sahi (NSE / F&amp;O; gold and silver stay on Angel One).</p>
      {s?.configured && (
        <dl className="kv" style={{ margin: '10px 0 4px' }}>
          <dt>Key</dt><dd>{s.key_id} · {s.totp ? 'TOTP (logs in by itself every day)' : 'Regular (approve it in Sahi every day)'}</dd>
          {s.updated_at && <><dt>Saved</dt><dd>{new Date(s.updated_at * 1000).toLocaleString('en-IN')}</dd></>}
          {s.status_message && <><dt>Note</dt><dd>{s.status_message}</dd></>}
        </dl>
      )}
      {s?.configured && !open && (
        <div className="row" style={{ gap: 8, marginTop: 8, flexWrap: 'wrap' }}>
          <button className="btn" onClick={() => { setOpen(true); setOk(''); setErr('') }}>Replace key</button>
          <button className="btn danger" disabled={remove.isPending}
            onClick={() => { if (window.confirm('Remove your Sahi trading key? REAL on Sahi stops (your account goes back to PAPER if you are on Sahi).')) remove.mutate() }}>Remove key</button>
        </div>
      )}
      {showForm && (
        <div className="keyform">
          <ol className="keysteps">
            <li>Sahi web app → profile → <b>API Dashboard</b> → <b>Create API key</b>, type <b>TOTP</b>.</li>
            <li>Scopes: <b>orders.write</b>, <b>orders.read</b>, <b>positions.read</b>, <b>funds.read</b> (and marketdata.read).</li>
            <li>Register this server's IP in the Sahi API dashboard (Sahi refuses orders from an unregistered IP).</li>
            <li>Copy the three values below. Never paste them in a chat or a message.</li>
          </ol>
          <div className="keygrid">
            {([['key_id', 'Key ID', 'text', 'pk_…'], ['secret', 'Secret', 'password', 'sahi_sk_… (shown once in Sahi)'],
              ['totp_secret', 'TOTP setup key', 'password', 'letters next to the QR code']] as const).map(([k, label, typ, ph]) => (
              <label key={k}>{label}<input type={typ} value={f[k]} onChange={set(k)} placeholder={ph} autoComplete="off" spellCheck={false} /></label>
            ))}
          </div>
          <div className="row" style={{ gap: 8, marginTop: 10 }}>
            <button className="btn primary" disabled={!f.key_id || !f.secret || save.isPending} onClick={() => save.mutate()}>{save.isPending ? 'Checking with Sahi…' : s?.configured ? 'Check and replace' : 'Save and test'}</button>
            {s?.configured && <button className="btn" onClick={() => { setOpen(false); setF({ key_id: '', secret: '', totp_secret: '' }) }}>Cancel</button>}
            <span className="sub">Sahi is asked first (login + a funds read, no order); a key it refuses is not saved.</span>
          </div>
        </div>
      )}
      {ok && <div className="alert ok" style={{ marginTop: 10 }}>{ok}</div>}
      {err && <div className="alert" role="alert" style={{ marginTop: 10 }}>{err}</div>}
    </div>
  )
}
