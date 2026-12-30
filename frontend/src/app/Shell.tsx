import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Notices } from './Notices'
import { useEffect, useState } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom'
import { get } from '../lib/api'
import { num, sign } from '../lib/format'
import { useSession } from '../lib/session'
import { fresh, useLiveTicks } from '../lib/stream'
import { warm, warmAll } from '../lib/warm'
import type { IndexQuote } from '../lib/types'
import { Icon, type IconName } from './Icon'
import { BrandMark } from './BrandMark'
import { BottomNav, Hamburger, NavBackdrop } from './MobileNav'
import { ThemeToggle } from './ThemeToggle'
import { WhatsNew } from './WhatsNew'
import { watchVersion } from '../lib/version'
import '../features/admin/admin.css'
import { DataSourceSwitch } from '../features/settings/dataSource'
import { IndexChart, MarketTicker, type TickerItem } from '../features/market/MarketTicker'

interface Item { to: string; label: string; icon: IconName; tone?: string }

const MAIN: Item[] = [
  { to: '/top-bottom', label: 'Top Bottom', icon: 'chart', tone: 'blue' },
  { to: '/advanced-top-bottom', label: 'Advanced Top Bottom', icon: 'chart', tone: 'sky' },
  { to: '/real-trades', label: 'Real Trades', icon: 'money', tone: 'green' },
  { to: '/auto-stocks', label: 'Auto Stocks', icon: 'stack', tone: 'emerald' },
  { to: '/weekly-hedge', label: 'Weekly Hedge', icon: 'chain', tone: 'orange' },
  { to: '/channel-break', label: 'Channel Break', icon: 'chart', tone: 'violet' },
  { to: '/expiry-break', label: 'Expiry Break', icon: 'flag', tone: 'teal' },
  { to: '/one-red', label: 'One Red', icon: 'chart', tone: 'violet' },
  { to: '/rsi-ha', label: 'RSI Heikin Ashi', icon: 'chart', tone: 'sky' },
  { to: '/positions', label: 'Positions', icon: 'stack', tone: 'purple' },
  { to: '/simulator', label: 'Options Simulator', icon: 'sim', tone: 'sky' },
  { to: '/options-journal', label: 'Options Journal', icon: 'chain', tone: 'orange' },
  { to: '/dry-run', label: 'Dry Run', icon: 'backtest', tone: 'emerald' },
  { to: '/builder', label: 'Strategy Builder', icon: 'builder', tone: 'violet' },
  { to: '/backtesting', label: 'Backtesting', icon: 'backtest', tone: 'blue' },
  { to: '/settings', label: 'Settings', icon: 'settings', tone: 'slate' },
]
// Not in the menu (owner, 18 Nov 2026: not used), but the pages still open from a direct link and keep their title.
const HIDDEN: Item[] = [
  { to: '/history', label: 'History', icon: 'history' },
]
function titleFor(pathname: string): string {
  const all = [...MAIN, ...HIDDEN, { to: '/account', label: 'Account', icon: 'user' as IconName }]
  return all.find((i) => pathname === i.to || pathname.startsWith(i.to + '/'))?.label ?? 'Algo Trading'
}

function IndexCard({ name, label }: { name: 'NIFTY' | 'BANKNIFTY'; label: string }) {
  const q = useQuery({ queryKey: ['index', name], queryFn: () => get<IndexQuote>(`/api/index/${name}`), refetchInterval: 15_000, retry: false })
  const d = q.data
  // the price itself is pushed tick by tick on every page; the 15 s query brings the previous close
  const token = name === 'BANKNIFTY' ? '99926009' : '99926000'
  const { ticks } = useLiveTicks([`NSE:${token}`])
  const t = ticks[token]
  // a tick of TODAY is compared with the last close before today (ref_today), whatever the 15 s answer still says (at the open it can still be the
  // day before's view); without one, the server's own view: the last session and its change
  const ref = fresh(t) && d?.ref_today ? d.ref_today : d?.prev_close
  const price = fresh(t) ? t.ltp : d?.price
  const change = price != null && ref ? price - ref : null
  const pct = change != null && ref ? (change / ref) * 100 : d?.pct
  // a click / tap opens the same live chart as the market bar
  const [open, setOpen] = useState(false)
  const item: TickerItem = { key: name, label: name === 'NIFTY' ? 'NIFTY 50' : 'BANKNIFTY', exchange: 'NSE', token, price: price ?? null, prev_close: ref ?? null,
    ref_today: d?.ref_today ?? null, change: change ?? null, pct: pct ?? null, live: fresh(t), session: d?.session ?? null, today: fresh(t) || d?.today }
  return (
    <>
      <button type="button" className="idxcard" onClick={() => setOpen(true)} aria-label={`${label}: open chart`}
        title={d ? `${d.live ? 'Live tick' : 'Last REST candle'} · previous close ${num(d.prev_close)} · tap for the chart` : 'Tap for the chart'}>
        <b>{label}</b>
        <span className="p num">{price != null ? num(price) : '–'}</span>{' '}
        {pct != null && <span className={`num ${sign(change ?? d?.change)}`} style={{ fontSize: 12 }}>{pct >= 0 ? '+' : ''}{pct.toFixed(2)}%</span>}
      </button>
      {open && <IndexChart item={item} onClose={() => { setOpen(false); (document.activeElement as HTMLElement | null)?.blur?.() }} />}
    </>
  )
}

export function Sidebar() {
  const { me, mode, logout, can } = useSession()
  return (
    <aside className="sidebar" id="app-sidebar">
      <NavLink className="logo brand" to="/top-bottom" aria-label="Algo Trading: home">
        <BrandMark size={36} />
        <span>Algo Trading<small>Research · Strategy</small><em className="brandline" /></span>
      </NavLink>
      {MAIN.map((i) => <NavItem key={i.to} item={i} />)}
      <div className="idxcards">
        <IndexCard name="NIFTY" label="NIFTY 50" />
        <IndexCard name="BANKNIFTY" label="BANKNIFTY" />
      </div>
      {mode === 'platform' && me && (
        <div className="accountbox">
          {can('system.read') && <NavLink className="navlink consolelink" to="/dev"><Icon name="shield" /><span>Developer console</span></NavLink>}
          {can('users.read') && <NavLink className="navlink consolelink" to="/admin"><Icon name="users" /><span>Admin console</span></NavLink>}
          <NavLink className="navlink" to="/account" title="Account and password"><Icon name="user" /><span>{me.user.name}</span></NavLink>
          <button className="navlink linkbtn" onClick={() => void logout()}><Icon name="logout" /><span>Sign out</span></button>
        </div>
      )}
    </aside>
  )
}

function NavItem({ item }: { item: Item }) {
  const qc = useQueryClient()
  const ahead = () => warm(qc, item.to)          // the page's code and data, fetched before the click lands (lib/warm.ts)
  return (
    <NavLink to={item.to} title={item.label} onMouseEnter={ahead} onFocus={ahead} onTouchStart={ahead}
      className={({ isActive }) => 'navlink' + (item.tone ? ` toned tone-${item.tone}` : '') + (isActive ? ' active' : '')}>
      {item.tone ? <i className="navicon"><Icon name={item.icon} /></i> : <Icon name={item.icon} />}
      <span>{item.label}</span>
    </NavLink>
  )
}

function StatusBar({ navOpen, onNav }: { navOpen: boolean; onNav: () => void }) {
  const { pathname } = useLocation()
  const ov = useQuery({ queryKey: ['shell', 'market'], queryFn: () => get<{ market_open: boolean; mcx_open?: boolean }>('/api/overview'), refetchInterval: 15_000, retry: false })
  const open = !!(ov.data?.market_open || ov.data?.mcx_open)
  // which exchange is open: GOLDTEN / SILVERMIC trade on MCX until 23:55, after NSE closed at 15:30 (it said 'Market closed', 17 Nov 2026)
  const mkt = ov.data ? `NSE ${ov.data.market_open ? 'open' : 'closed'} · MCX ${ov.data.mcx_open ? 'open' : 'closed'}` : 'Market'
  const br = useQuery({ queryKey: ['broker'], queryFn: () => get<{ effective_mode: string }>('/api/me/broker'), refetchInterval: 60_000, retry: false })
  const real = br.data?.effective_mode === 'real'
  const connected = (br.data as { status?: string } | undefined)?.status === 'connected'
  const fu = useQuery({ queryKey: ['broker-funds'], queryFn: () => get<{ connected: boolean; available_cash?: number | null; span_margin?: number | null; exposure_margin?: number | null; error?: string }>('/api/me/broker/funds'),
    enabled: connected, refetchInterval: 60_000, retry: false })
  const f = fu.data
  const rs = (v: number | null | undefined) => (v == null ? '–' : '₹' + Math.round(v).toLocaleString('en-IN'))
  return (
    <header className="topbar">
      <Hamburger open={navOpen} onClick={onNav} />
      <span className="title">{titleFor(pathname)}</span>
      <span className="spacer" />
      <span className={'pill' + (open ? ' open' : '')} title="NSE 09:15-15:30 IST, MCX 09:00-23:55 IST, Mon-Fri.">
        <i />{mkt}
      </span>
      <DataSourceSwitch />
      {connected && f?.connected && (
        <Link to="/settings" className="pill marginpill" style={{ textDecoration: 'none', color: 'inherit' }} title={f.error ?? `Angel One margin available. Used: SPAN ${rs(f.span_margin)} · Exposure ${rs(f.exposure_margin)}. Updated every minute.`}>
          <b>Angel One</b>&nbsp;{f.error ? 'not reachable' : `margin ${rs(f.available_cash)}`}
        </Link>
      )}
      {real ? (
        <Link to="/settings" className="pill real" title="Real mode is switched on for your Angel One account. Click to see your limits."><b>REAL</b>&nbsp;armed</Link>
      ) : (
        <span className="pill paper" title="Paper trading and research only. No order is sent to a broker."><b>PAPER</b>&nbsp;no orders</span>
      )}
      <ThemeToggle />
    </header>
  )
}

/** The frame around every signed-in page: left navigation (admin and developer groups only for those roles), status bar, and the page. */
export function Shell() {
  const [nav, setNav] = useState(false)
  const qc = useQueryClient()
  const { mode, me } = useSession()
  const signedIn = mode !== 'platform' || !!me
  useEffect(() => (signedIn ? warmAll(qc) : undefined), [qc, signedIn])     // the chart pages open at once (lib/warm.ts)
  useEffect(() => watchVersion(), [])           // a newer version live: the open page reloads itself (lib/version.ts)
  return (
    <div className={'shell' + (nav ? ' nav-open' : '')}>
      <Sidebar />
      <NavBackdrop open={nav} onClose={() => setNav(false)} />
      <StatusBar navOpen={nav} onNav={() => setNav((v) => !v)} />
      <MarketTicker />
      <Notices />
      <Outlet />
      <BottomNav moreOpen={nav} onMore={() => setNav((v) => !v)} />
      {signedIn && <WhatsNew />}
    </div>
  )
}

