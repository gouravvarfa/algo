from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import re
import urllib.parse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.gzip_mw import SelectiveGZip
from app.live import stream as live_stream
from app.ops import flags as ops_flags
from app.paper_trading.engine import DEFAULT_LOOKBACK_DAYS, TIMEFRAMES, PaperEngine, PaperError
from app.providers.angelone_provider import AngelOneProvider
from app.options import api as options_api
from app.options import collector as option_collector
from app import auth, auth_api
from app import admin_extra, admin_view, data_source, fast_json, option_journal, user_data
from app.broker import api as broker_api
from app.ops import api as ops_api, context as ops_context, selftests as ops_selftests, stats as ops_stats
from app.security import authz, mode as login_mode
from app.security.users import AuthError
from app.services import angelone_credential_store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")

engine: "data_source.EngineGroup | None" = None     # the Angel One engine (+ the Sahi engine once a Sahi key exists): see app/data_source.py
hub: live_stream.StreamHub | None = None
hedge_runner = None                                   # Weekly Hedge (app/hedge.py): paper only
one_red_runner = None                                 # One Red (app/one_red.py): NIFTY ATM call, 3 / 5 / 15-minute books, paper only
rsi_ha_runner = None                                  # RSI Reversal · Heikin Ashi (app/rsi_ha.py): NIFTY ATM call / put, paper only


@asynccontextmanager
async def lifespan(_: FastAPI):
    global engine, hub, hedge_runner, one_red_runner, rsi_ha_runner
    from app.ops import logbuffer
    logbuffer.install()                   # the developer's Live logs page reads this copy (the server's logs go to the journal)
    provider = AngelOneProvider()
    angel = PaperEngine(provider)
    engine = data_source.EngineGroup(angel)          # lookups search both engines; adds go to the person's engine; the rest is Angel One's
    data_source.group = engine
    options_api.provider = provider
    options_api.live_engine = angel      # live option chain shares the Angel One engine's single WebSocket feed
    ops_context.engine = engine          # the developer panel reads the engine's health from here
    hub = live_stream.StreamHub(engine.feed)       # pushes the live ticks to browsers; it only listens, the paper engine is untouched
    engine.feed.listeners.append(hub.on_tick)
    ops_context.stream_hub = hub
    angel.start()
    from app.broker import tb_real
    angel.real = tb_real.RealTB()        # real Top-Bottom orders for accounts that switched them on (nothing happens for anybody else)
    angel.real.tick_minutes = angel.feed.builder.minutes   # today's minutes from live ticks, for the 15-minute rule of a flat real account
    angel.real.start()
    try:
        engine.start_sahi()               # only when the admin has saved a Sahi API key; Sahi engines never send an order
    except Exception:
        logging.getLogger(__name__).exception("the Sahi engine did not start; everything on Angel One goes on")
    try:                                  # legs saved before the options journal existed go into it once (idempotent)
        from app.db import platform_db
        _c = platform_db.connect()
        try:
            option_journal.backfill(_c)
        finally:
            _c.close()
    except Exception as e:                # the journal must never stop the app from starting
        logging.getLogger(__name__).warning("options journal backfill failed: %s", e)
    asyncio.create_task(options_api.warm())
    asyncio.create_task(option_collector.loop(provider))   # daily after-close 1-minute option download (REST only; the WebSocket feed is untouched)
    from app import nifty_fut_candles
    asyncio.create_task(nifty_fut_candles.loop(provider))  # NIFTY futures 15-minute candles into the candle store, hourly, same session (charts / research)
    asyncio.create_task(_selftest_loop())                  # known-answer checks every 10 minutes (developer panel)
    from app.ops import market_calendar
    asyncio.create_task(market_calendar.loop())             # NSE trading holidays into the market calendar (at start, then every 12 h)
    from app import auto_picks
    asyncio.create_task(auto_picks.loop(engine))            # Auto stocks: the scanner rule once a trading day after 16:00 IST (paper only)
    from app import hedge
    hedge_runner = hedge.Runner(angel)
    asyncio.create_task(hedge_runner.loop())               # Weekly Hedge: entries, 15-minute line checks and expiry settlement (paper only)
    from app import channel_break
    channel_break.start(engine)                            # Channel Break: one runner per data source (Angel One / Sahi), ATM call / put (paper only)
    from app import one_red
    one_red_runner = one_red.Runner(angel)
    asyncio.create_task(one_red_runner.loop())             # One Red (back 24 Dec 2026, its old rules): ATM call premium setups, entries, exits (paper only)
    from app import rsi_ha
    rsi_ha_runner = rsi_ha.Runner(one_red_runner)            # RSI Reversal · Heikin Ashi (24 Dec 2026): reads One Red's NIFTY 3-minute candles (paper only)
    asyncio.create_task(rsi_ha_runner.loop())
    yield
    await angel.real.stop()
    await engine.stop_sahi()
    await angel.stop()


async def _selftest_loop():
    while True:
        try:
            await asyncio.to_thread(ops_selftests.run_all)
        except Exception:
            logging.getLogger("ops").exception("self-test run failed")
        await asyncio.sleep(600)


app = FastAPI(title="Top-Bottom Paper Trader", lifespan=lifespan)


@app.middleware("http")
async def request_metrics(request, call_next):
    """Per-route timing and error counts for the developer panel (route TEMPLATE, e.g. /api/instruments/{instrument_id}, never raw ids)."""
    import time as _t
    t0 = _t.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        ops_stats.record_request(getattr(route, "path", request.url.path), (_t.perf_counter() - t0) * 1000, status)
app.include_router(options_api.router)
app.include_router(auth_api.router)
app.include_router(ops_api.router)
app.include_router(user_data.router)
app.include_router(broker_api.router)
app.include_router(admin_view.router)
app.include_router(admin_extra.router)
app.include_router(option_journal.router)
app.include_router(data_source.router)
app.add_exception_handler(AuthError, auth_api.handle_auth_error)
app.add_middleware(SelectiveGZip)                 # outermost: compresses scripts, styles and JSON for browsers that accept it (never the live stream)


@app.middleware("http")
async def require_login(request, call_next):
    """Which login applies is decided by app/security/mode.py: 'platform' (password + TOTP, server-side sessions, auth_api.gate),
    'legacy' (the old single-user login of app/auth.py, below) or 'open' (no login, local use). Pages redirect to /login, APIs answer 401."""
    current = login_mode.current()
    if current == "open":
        return await call_next(request)
    if current == "platform":
        blocked = auth_api.gate(request)
        return blocked if blocked is not None else await call_next(request)
    path = request.url.path
    if path in ("/login", "/healthz", "/api/auth/mode", "/app") or path.startswith("/app/"):
        return await call_next(request)
    if auth.valid_session(request.cookies.get(auth.COOKIE)):
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"detail": "login required"}, status_code=401)
    return RedirectResponse("/login", status_code=303)


# ---- the React app (frontend/, built with `npm run build`) is served under /app --------------------------------------------------------
FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
for _sub in ("assets", "fonts"):
    if (FRONTEND_DIST / _sub).is_dir():
        app.mount(f"/app/{_sub}", StaticFiles(directory=FRONTEND_DIST / _sub), name=f"app-{_sub}")


_ROOT_FILE_TYPES = {".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}
_ROOT_FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


@app.get("/app")
@app.get("/app/{path:path}")
async def react_app(path: str = ""):
    # the build's id: an open page asks for it every 15 s and reloads itself when a newer build is live (frontend/src/lib/version.ts; owner,
    # 23 Dec 2026: the app updates itself after every deploy, as the scanner does). Never cached, like the page itself; a build without it
    # (or none) answers 404, never the page, so an old page just asks again.
    if path == "version.json":
        f = FRONTEND_DIST / "version.json"
        if f.is_file():
            return FileResponse(f, media_type="application/json", headers={"Cache-Control": "no-store"})
        return JSONResponse({"build": None}, status_code=404, headers={"Cache-Control": "no-store"})
    # a real file in the build's top folder (the browser-tab icon) is sent as itself: before, /app/favicon.svg answered with the page, so the tab
    # never showed the icon (18 Nov 2026). Only a plain file name with one of these types; every other path is a page of the React app.
    if _ROOT_FILE_NAME.fullmatch(path or "") and (FRONTEND_DIST / path).suffix.lower() in _ROOT_FILE_TYPES and (FRONTEND_DIST / path).is_file():
        return FileResponse(FRONTEND_DIST / path, media_type=_ROOT_FILE_TYPES[(FRONTEND_DIST / path).suffix.lower()], headers={"Cache-Control": "public, max-age=86400"})
    index = FRONTEND_DIST / "index.html"
    if not index.exists():
        return PlainTextResponse("The React app is not built yet: run `npm install && npm run build` inside the frontend folder.", status_code=503)
    return FileResponse(index, headers={"Cache-Control": "no-store"})


def _to_app(request: Request, path: str) -> RedirectResponse:
    """Old addresses (/simulator, /login, /setup/<token> ...) keep working: they lead to the same page in the React app, query string included."""
    q = request.url.query
    return RedirectResponse(f"/app{path}" + (f"?{q}" if q else ""), status_code=307, headers={"Referrer-Policy": "no-referrer"})


@app.get("/login")
async def login_page(request: Request):
    return _to_app(request, "/login")


@app.post("/login")
async def login_submit(request: Request):
    ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "?")
    if auth.throttled(ip):
        return RedirectResponse("/login?e=wait", status_code=303)
    form = urllib.parse.parse_qs((await request.body()).decode("utf-8", "replace"))
    user, pw = (form.get("username") or [""])[0], (form.get("password") or [""])[0]
    if not auth.enabled() or not auth.login(user, pw):
        auth.record_failure(ip)
        return RedirectResponse("/login?e=1", status_code=303)
    resp = RedirectResponse("/", status_code=303)
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    resp.set_cookie(auth.COOKIE, auth.make_session(user), max_age=auth.SESSION_SECONDS, httponly=True, samesite="strict", secure=secure)
    return resp


@app.get("/setup/{token}")
async def setup_page(token: str, request: Request):
    # the one-time setup link an admin hands to a new user: the React page checks the token with /api/auth/setup/{token}
    return _to_app(request, f"/setup/{token}")


@app.get("/account")
async def account_page(request: Request):
    return _to_app(request, "/account")


@app.get("/logout")
async def logout(request: Request):
    auth_api.end_current_session(request)          # platform mode: close the server-side session (does nothing in the other modes)
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(auth.COOKIE)
    auth_api.clear_cookies(resp)
    return resp


@app.get("/top-bottom")
@app.get("/journal")
@app.get("/builder")
@app.get("/backtesting")
@app.get("/history")
@app.get("/simulator")
@app.get("/settings")
@app.get("/options")
async def old_page_address(request: Request):
    # every page is now in the React app; /journal was the old name of Top Bottom
    path = request.url.path
    return _to_app(request, "/top-bottom" if path == "/journal" else path)


def _owner(request: Request) -> str | None:
    """The platform user whose data this request may touch (None = no login: the single local watchlist). The id comes from the session only."""
    u = getattr(request.state, "user", None)
    if u is not None and authz.is_owner(u):
        engine.adopt_orphans(u["id"])           # the watchlist and journal from before user accounts belong to the first account
    return u["id"] if u else None


@app.get("/api/journal")
async def journal_api(request: Request, limit: int = 300):
    return engine.journal(max(1, min(limit, 5000)), owner=_owner(request)) if engine else []


@app.get("/api/dry-run")
async def dry_run_api(request: Request, limit: int = 300):
    from app.paper_trading import dryrun
    return dryrun.read(_owner(request), max(1, min(limit, 5000)))


def _still_signed_in(request: Request) -> bool:
    """The same login check every request goes through, asked again while a live stream is open (so the daily 04:00 sign-out cuts it off)."""
    current = login_mode.current()
    if current == "open":
        return True
    if current == "platform":
        return auth_api.gate(request) is None
    return bool(auth.valid_session(request.cookies.get(auth.COOKIE)))


@app.get("/api/stream")
async def stream_api(request: Request, tokens: str = ""):
    """Live ticks pushed to the browser (SSE). `tokens` = EXCHANGE:TOKEN list, e.g. NFO:61466,NSE:99926009. The login applies like on every /api route."""
    if hub is None or not ops_flags.get("feature.stream"):
        raise HTTPException(503, "the live stream is switched off")
    try:
        specs = live_stream.parse_specs(tokens)
        user = (getattr(request.state, "user", None) or {}).get("id")
        client = hub.open(user, specs, request.headers.get("user-agent", ""))
    except live_stream.StreamError as exc:
        raise HTTPException(400, str(exc))
    from fastapi.responses import StreamingResponse
    return StreamingResponse(hub.events(client, lambda: _still_signed_in(request)), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no", "Connection": "keep-alive"})


@app.get("/api/shadow")
async def shadow_api(request: Request):
    if engine is None:
        return {"enabled": False, "accounts": []}
    return engine.shadow_view(_owner(request))


def _market_engine(request: Request):
    """Angel One's engine, or Sahi's for a person whose market data is Sahi (their bar and index charts then come from Sahi too)."""
    u = getattr(request.state, "user", None)
    return data_source.market_engine(u["id"] if u else None) or engine


@app.get("/api/market/ticker")
async def market_ticker(request: Request):
    """The scrolling market bar: index prices and day change (display only)."""
    from app.paper_trading.engine import NSE, SESSIONS, market_open
    if engine is None:
        return {"items": [], "nse_open": False, "mcx_open": False}
    eng = _market_engine(request)
    return {"items": eng.ticker(), "nse_open": market_open(session=NSE), "mcx_open": market_open(session=SESSIONS["MCX"]),
            "source": getattr(eng, "source", "angel")}


@app.get("/api/market/chart/{key}")
async def market_chart(key: str, request: Request, tf: str = "1D"):
    """Candles of one market-bar index (opened by a click on the bar)."""
    from app.paper_trading.engine import INDEX_CHART_TF
    key = key.upper()
    if engine is None or tf not in INDEX_CHART_TF:
        raise HTTPException(404, "unknown index or timeframe")
    eng = _market_engine(request)
    idx = eng._tick_idx()
    if key not in idx:
        raise HTTPException(404, "unknown index or timeframe")
    try:
        return {"key": key, "label": idx[key][2], "tf": tf, "source": getattr(eng, "source", "angel"), **await eng.index_chart(key, tf)}
    except Exception as exc:
        raise HTTPException(502, f"chart unavailable: {str(exc)[:80]}")


@app.get("/api/index/{name}")
async def index_quote(name: str, request: Request):
    name = name.upper()
    if engine is None or name not in ("BANKNIFTY", "NIFTY"):
        raise HTTPException(404, "unknown index")
    eng = _market_engine(request)
    if name not in eng._idx():
        eng = engine
    try:
        return await eng.index_quote(name)
    except Exception as exc:
        raise HTTPException(502, f"index quote unavailable: {exc}")


@app.get("/api/collector")
async def collector_status():
    return option_collector.status()


@app.get("/healthz")
async def healthz():
    return {"ok": True, "paper_engine_last_tick": engine.last_tick.isoformat() if engine and engine.last_tick else None, "feed": engine.feed.status() if engine else None}


@app.middleware("http")
async def static_revalidate(request, call_next):
    # browsers kept a stale theme.css/shell.js after UI changes; make them revalidate (cheap 304 when unchanged)
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    elif response.status_code in (200, 304) and path.startswith("/app/assets/"):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"       # Vite puts a content hash in every file name: a changed file has a new name
    elif response.status_code in (200, 304) and path.startswith("/app/fonts/"):
        response.headers["Cache-Control"] = "public, max-age=2592000"                   # fonts keep their names, but almost never change
    return response


class AddInstrument(BaseModel):
    symbol: str
    instrument_type: str = "EQUITY"
    timeframe: str = "15m"
    size: int = 1  # equity: shares, future: lots
    lookback_days: int | None = None


@app.get("/")
async def index():
    return RedirectResponse("/app/", status_code=307)   # the React app is the home page


@app.get("/api/overview")
async def overview(request: Request):
    data = engine.overview(owner=_owner(request))
    data["angelone_configured"] = angelone_credential_store.is_configured()
    data["timeframes"] = list(TIMEFRAMES)
    data["default_lookback_days"] = DEFAULT_LOOKBACK_DAYS
    return fast_json.response(data)                  # the same JSON without FastAPI's slow walk of every value (app/fast_json.py)


@app.get("/api/instruments/{instrument_id}")
async def instrument(instrument_id: str, request: Request):
    if engine.owned(instrument_id, _owner(request)) is None:
        raise HTTPException(404, "Instrument not found")
    snap = engine.snapshots.get(instrument_id)
    if snap is None:
        raise HTTPException(503, engine.errors.get(instrument_id, "Not evaluated yet"))
    return fast_json.cached_response("snap:" + instrument_id, snap)      # written once per evaluation, not once per 2-second poll


@app.get("/api/instruments/{instrument_id}/candles")
async def instrument_candles(instrument_id: str, request: Request, minutes: int = 15, days: int = 10):
    """Intraday candles of the instrument's ACTIVE contract for the chart (15 minutes by default), made from the stored 1-minute candles and the
    live ticks. Read-only: no request goes to Angel One. Display only: the strategy itself is unchanged."""
    if engine.owned(instrument_id, _owner(request)) is None:
        raise HTTPException(404, "Instrument not found")
    snap = engine.snapshots.get(instrument_id)
    if snap is None:
        raise HTTPException(503, engine.errors.get(instrument_id, "Not evaluated yet"))
    from app import intraday_chart
    from app.paper_trading.engine import now_ist
    inst = snap["instrument"]
    size, days = max(1, min(int(minutes), 60)), max(1, min(int(days), 30))
    body = await intraday_chart.body(str(inst.get("token")), size, days, inst.get("exch_seg") or "NFO", inst.get("trading_symbol"), engine.feed, now_ist())
    return Response(body, media_type="application/json")        # read off the event loop, kept between asks (app/intraday_chart.py)


@app.post("/api/instruments")
async def add_instrument(body: AddInstrument, request: Request):
    owner = _owner(request)
    if getattr(request.state, "user", None) is not None and not (body.symbol.strip().upper() == "BANKNIFTY" and body.instrument_type.upper() == "FUTURE" and body.timeframe == "1D"):
        # with accounts, a person only gets the BankNifty strategy on their own; every other symbol is assigned by an admin
        raise HTTPException(403, "Only an admin can assign a strategy for another symbol.")
    try:
        inst = await engine.add(body.symbol, body.instrument_type, body.timeframe, body.size, body.lookback_days, owner=owner)
    except PaperError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"Angel One error: {exc}")
    return {"instrument": inst.model_dump(), "error": engine.errors.get(inst.id)}


class DirectionBody(BaseModel):
    long_only: bool


@app.put("/api/instruments/{instrument_id}/direction")
async def set_direction(instrument_id: str, body: DirectionBody, request: Request):
    """'BUY + SELL' (default) or 'Only BUY' for one strategy (owner, 7 Dec 2026). Changed only while no SELL is open (paper or real): a SELL that
    disappeared from the strategy would leave nothing to close it."""
    inst = engine.owned(instrument_id, _owner(request))
    if inst is None:
        raise HTTPException(404, "Instrument not found")
    if bool(getattr(inst, "long_only", False)) == body.long_only:
        return {"long_only": body.long_only}
    pos = (engine.snapshots.get(instrument_id) or {}).get("position") or {}
    rt = getattr(engine, "real", None)
    real = (rt.state.get((inst.owner, instrument_id)) or {}) if rt is not None and inst.owner else {}
    rp, pe = real.get("position") or {}, real.get("pending_entry") or {}
    if pos.get("direction") == "SELL" or rp.get("side") == "SELL" or pe.get("side") == "SELL":
        raise HTTPException(409, "A SELL is open on this strategy. Change BUY + SELL / Only BUY after it closes.")
    inst.long_only = body.long_only
    e = engine.engine_of(instrument_id)
    e._save()
    await engine.refresh_one(inst)
    return {"long_only": inst.long_only}


def _owner_only(request: Request) -> str:
    u = getattr(request.state, "user", None)
    if u is None or not authz.is_owner(u):
        raise HTTPException(403, "Only the owner can see Auto stocks.")
    return u["id"]


class HedgeLines(BaseModel):
    lines: list[dict]


class HedgeSettings(BaseModel):
    enabled: bool | None = None
    capital: float | None = None
    as_if_real: bool | None = None             # owner, 30 Dec 2026: the parallel as-if-real book (real depth slippage + per-broker charges)


class HedgeEventDays(BaseModel):
    dates: list[str]


def _hedge_lock():
    return hedge_runner.lock if hedge_runner is not None else asyncio.Lock()


def _hedge_payload(u: dict, st: dict) -> dict:
    """The hedge view plus the market-wide event / result days and the page's event banner (owner rule 1, Malkansview)."""
    from app import hedge
    from app.paper_trading.engine import now_ist
    next_td = hedge_runner._next_trading_day if hedge_runner is not None else (lambda day: hedge.next_trading_day(day, lambda d: False))
    notice = hedge.event_notice(st.get("event_days") or [], now_ist().date(), next_td)
    return {**hedge.view(u, hedge_runner), "event_days": st.get("event_days", []), "event_notice": notice}


@app.get("/api/hedge")
async def hedge_view(request: Request):
    """Weekly Hedge (owner, 16 Dec 2026): the person's own lines, paper position, weeks and log."""
    from app import hedge
    me = _logged_in(request)
    async with _hedge_lock():
        st = hedge.load_state()
        u = hedge.user_state(st, me["id"])
    return _hedge_payload(u, st)


@app.post("/api/hedge/event-days")
async def hedge_event_days(body: HedgeEventDays, request: Request):
    """Owner rule 1 (Malkansview, 29 Dec 2026): the market-wide event / result days on which the Weekly Hedge takes no new entry and no roll."""
    from app import hedge
    from app.paper_trading.engine import now_ist
    me = _logged_in(request)
    async with _hedge_lock():
        st = hedge.load_state()
        u = hedge.user_state(st, me["id"])
        hedge.set_event_days(st, body.dates)
        clean = st.get("event_days", [])
        hedge.note(u, f"event / result days set: {', '.join(clean) or 'none'} (rule 1: flat across each event — squared off near 15:20 the day before, re-entered 09:30 the day after)", now_ist())
        hedge.save_state(st)
    return _hedge_payload(u, st)


@app.post("/api/hedge/lines")
async def hedge_lines(body: HedgeLines, request: Request):
    from app import hedge
    from app.paper_trading.engine import now_ist
    me = _logged_in(request)
    async with _hedge_lock():
        st = hedge.load_state()
        u = hedge.user_state(st, me["id"])
        hedge.set_lines(u, body.lines, now_ist())
        hedge.save_state(st)
    return {"lines": u["lines"]}


@app.post("/api/hedge/settings")
async def hedge_settings(body: HedgeSettings, request: Request):
    from app import hedge
    from app.paper_trading.engine import now_ist
    me = _logged_in(request)
    async with _hedge_lock():
        st = hedge.load_state()
        u = hedge.user_state(st, me["id"])
        now = now_ist()
        if body.capital is not None:
            if not 100_000 <= body.capital <= 1_000_000_000:
                raise HTTPException(400, "capital must be between Rs 1 lakh and Rs 100 crore")
            u["capital"] = round(body.capital)
            hedge.note(u, f"capital set to Rs {u['capital']:,.0f} (lots = 2% of it / the worst one-side loss per lot)", now)
        if body.enabled is not None and body.enabled != u["enabled"]:
            u["enabled"] = body.enabled
            hedge.note(u, "switched ON (paper)" if body.enabled else "switched OFF: no new entry; an open position is still managed till its expiry"
                       , now)
        if body.as_if_real is not None and bool(body.as_if_real) != bool(u.get("as_if_real")):
            u["as_if_real"] = bool(body.as_if_real)
            if u["as_if_real"]:
                from app import hedge_real
                u.setdefault("real_book", hedge_real.new_book(u.get("real_brokerage")))
                u["real_since"] = now.strftime("%Y-%m-%d %H:%M")
                hedge.note(u, "as-if-real book ON: from the next fill every entry / roll / exit is accounted like real money "
                              "(real order-book slippage + per-broker charges); the live paper book is unchanged", now)
            else:
                hedge.note(u, "as-if-real book OFF: the book is kept, no further fills are mirrored", now)
        hedge.save_state(st)
    return _hedge_payload(u, st)


@app.get("/api/hedge/real")
async def hedge_real_view(request: Request):
    """The as-if-real Weekly Hedge book (owner, 30 Dec 2026): dual-ledger P&L (Sahi + Angel One), the roll-by-roll history
    with slippage / charges, and progress against the 2 % month target. Read-only; separate from /api/hedge."""
    from app import hedge
    me = _logged_in(request)
    async with _hedge_lock():
        st = hedge.load_state()
        u = hedge.user_state(st, me["id"])
    return hedge.real_view(u)


# ---- Advanced Top Bottom (owner, 30 Dec 2026): the Top Bottom system on a Heikin-Ashi line, each person's OWN stocks
# (add / remove), paper only — no admin list, no auto-picking, nothing places a real order. See app/adv_top_bottom.py.
class AdvTbStock(BaseModel):
    symbol: str


_adv_tb_lock = asyncio.Lock()
_ADV_TB_CACHE: "dict[str, tuple[float, dict]]" = {}      # symbol -> (monotonic fetched_at, view); daily data, cached a while
_ADV_TB_TTL = 900.0


async def _adv_tb_eval(symbol: str, now) -> dict:
    import time as _time
    hit = _ADV_TB_CACHE.get(symbol)
    if hit and _time.monotonic() - hit[0] < _ADV_TB_TTL:
        return hit[1]
    if engine is None:
        return {"symbol": symbol, "error": "starting"}
    from app import adv_top_bottom as adv
    try:
        view = await adv.evaluate(engine.angel.provider, symbol, now)
    except LookupError:
        return {"symbol": symbol, "error": "not found"}
    except Exception:
        logging.getLogger(__name__).exception("adv-top-bottom: %s failed", symbol)
        hit = _ADV_TB_CACHE.get(symbol)          # on a throttle, show the last-known view (stale) rather than an error
        if hit:
            return {**hit[1], "stale": True}
        return {"symbol": symbol, "error": "could not evaluate"}
    _ADV_TB_CACHE[symbol] = (_time.monotonic(), view)
    return view


@app.get("/api/adv-top-bottom")
async def adv_tb_view(request: Request):
    """Each of the person's own stocks evaluated on its Heikin-Ashi Top Bottom line (position, levels, trades). Read-only."""
    from app import adv_top_bottom as adv
    from app.paper_trading.engine import now_ist
    me = _logged_in(request)
    now = now_ist()
    async with _adv_tb_lock:
        st = adv.load_state()
        u = adv.user_state(st, me["id"])
        stocks = list(u["stocks"])
        logrows = u.get("log", [])[:50]
    sem = asyncio.Semaphore(3)

    async def _one(sym: str) -> dict:
        async with sem:
            return await _adv_tb_eval(sym, now)

    views = await asyncio.gather(*[_one(s) for s in stocks]) if stocks else []
    return {"stocks": list(views), "symbols": stocks, "log": logrows, "universe": adv.universe(), "indices": list(adv.INDICES),
            "rules": {"breakeven_pct": round(adv.STOCK_BREAKEVEN_PCT * 100), "index_breakeven_pct": 2,
                      "max_stocks": adv.MAX_STOCKS, "swing_bars": 1}}


@app.post("/api/adv-top-bottom/add")
async def adv_tb_add(body: AdvTbStock, request: Request):
    """Add one stock to the person's own Advanced Top Bottom list."""
    from app import adv_top_bottom as adv
    from app.paper_trading.engine import now_ist
    me = _logged_in(request)
    async with _adv_tb_lock:
        st = adv.load_state()
        u = adv.user_state(st, me["id"])
        ok, msg = adv.add_stock(u, body.symbol, now_ist())
        if ok:
            adv.save_state(st)
        symbols = list(u["stocks"])
    return {"ok": ok, "message": msg, "symbols": symbols}


@app.post("/api/adv-top-bottom/remove")
async def adv_tb_remove(body: AdvTbStock, request: Request):
    """Remove one specific stock from the person's own Advanced Top Bottom list."""
    from app import adv_top_bottom as adv
    from app.paper_trading.engine import now_ist
    me = _logged_in(request)
    async with _adv_tb_lock:
        st = adv.load_state()
        u = adv.user_state(st, me["id"])
        ok, msg = adv.remove_stock(u, body.symbol, now_ist())
        if ok:
            adv.save_state(st)
        symbols = list(u["stocks"])
    return {"ok": ok, "message": msg, "symbols": symbols}


class ChannelSettings(BaseModel):
    enabled: bool | None = None
    capital: float | None = None
    risk_pct: float | None = None
    book: str | None = None                    # "sell": the switch of Option Selling (rule 7); "expiry": Expiry Break's (rule 8); else Option Buying's


@app.get("/api/channel-break")
async def channel_view(request: Request, h: str = "", t: str = "", b: str = ""):
    """Channel Break (app/channel_break.py): the person's paper book, today's lines, setups, the future's 15 / 3-minute candles and the
    option charts, from their own data source (Sahi or Angel One). From memory, kept between polls (channel_break.page_json): no lock, no
    file, nothing the trading loop waits for. h / t: the keys of the 15-minute history and the trade list the browser already holds.
    b=sell: the Option Selling tab (its own trades and P&L); b=expiry: the Expiry Break page (rule 8, its own book); else Option Buying."""
    me = _logged_in(request)
    from app import channel_break as cb
    from app.paper_trading.engine import now_ist
    r = cb.runner_for(me["id"])
    st = cb.BOOK.state()
    u = cb.user_state(st, me["id"])
    book = b if b in ("sell", "expiry") else "buy"
    return Response(cb.page_json(st, u, r, now_ist(), have_hist=h, have_trades=t, book=book).encode("utf-8"), media_type="application/json")


@app.post("/api/channel-break/settings")
async def channel_settings(body: ChannelSettings, request: Request):
    me = _logged_in(request)
    from app import channel_break as cb
    from app.paper_trading.engine import now_ist
    now = now_ist()
    st = cb.BOOK.state()                       # the runners' own book in memory (a copy read from the file would be overwritten by them)
    u = cb.user_state(st, me["id"])
    sb, eb = cb.sell_book(u), cb.expiry_book(u)
    book = body.book if body.book in ("sell", "expiry") else "buy"
    if body.capital is not None and body.capital >= 10_000:
        u["capital"] = float(body.capital)
        for lg in (u, sb, eb):                  # one capital for all three books; each book's P&L stays its own
            cb.note(lg, f"capital set to Rs {u['capital']:,.0f} (Option Buying, Option Selling and Expiry Break)", now)
    if body.risk_pct is not None and 0 < body.risk_pct <= 10:
        u["risk_pct"] = float(body.risk_pct)
        for lg in (u, sb, eb):
            cb.note(lg, f"risk set to {u['risk_pct']:g}% of the capital (Rs {u['capital'] * u['risk_pct'] / 100:,.0f} a trade, all three books)", now)
    bk = sb if book == "sell" else eb if book == "expiry" else u
    if body.enabled is not None and body.enabled != bk["enabled"]:
        bk["enabled"] = body.enabled
        what = {"sell": "Option Selling", "expiry": "Expiry Break"}.get(book, "Option Buying")
        cb.note(bk, f"{what} switched ON (paper)" if body.enabled else f"{what} switched OFF: no new entry; an open trade is still managed", now)
    cb.BOOK.save()
    return cb.view(st, u, cb.runner_for(me["id"]), now, book=book)


@app.get("/api/channel-break/manual")
@app.post("/api/channel-break/manual")
async def channel_manual(request: Request, side: str = "PUT"):
    """Owner's one-off manual paper entry at the live price (both books), on the person's own runner. No auto-rule change.
    GET too, so the owner can fire it from a tapped link in their logged-in browser."""
    me = _logged_in(request)
    from app import channel_break as cb
    from app.paper_trading.engine import now_ist
    side = "PUT" if str(side).upper() not in ("CALL", "CE") else "CALL"
    r = cb.runner_for(me["id"])
    if r is None:
        return {"ok": False, "why": "no runner for this person"}
    u = cb.user_state(cb.BOOK.state(), me["id"])
    return r.manual_break(u, now_ist(), side)


class OneRedSettings(BaseModel):
    enabled: bool | None = None
    capital: float | None = None
    risk_pct: float | None = None


def _one_red_lock():
    return one_red_runner.lock if one_red_runner is not None else asyncio.Lock()


@app.get("/api/one-red")
async def one_red_view(request: Request):
    """One Red (owner, 18 Dec 2026; back in the menu 24 Dec 2026): the live setup with its lots worked out, the person's paper trade and
    history, and the 3 / 5 / 15-minute books side by side. Sent with fast_json (the page polls every 3 seconds in market hours)."""
    from app import one_red
    from app.paper_trading.engine import now_ist
    me = _logged_in(request)
    async with _one_red_lock():
        st = one_red.load_state()
        u = one_red.user_state(st, me["id"])
        today = now_ist().date()
        cmp = one_red.compare(st, me["id"], one_red_runner, today)     # the 3 / 5 / 15-minute books side by side (owner, 19 Dec 2026)
        return fast_json.response({**one_red.view(st, u, one_red_runner, today), "compare": cmp})


@app.get("/api/one-red/chart")
async def one_red_chart(request: Request, tf: int = 3):
    """One Red: the ATM call's chart (the person's open call, else today's watched ATM call) and NIFTY's, in 1, 3, 5 or 15-minute candles. 5 and 15
    show that timeframe's own book: its call, its trade's lines or its setup (owner, 19 Dec 2026: "5 minute rahe toh waha par uska atm ka chart or index").
    tf 10 is the 10★ book (24 Dec 2026): 3-minute charts, its own trade, and its lines on NIFTY (where its rules are read) with the 10 EMA."""
    from app import data_source, one_red
    from app.paper_trading.engine import now_ist
    me = _logged_in(request)
    async with _one_red_lock():
        st = one_red.load_state()
        u = one_red.user_state(st, me["id"])
        tf = tf if tf in (1, 3, 5, 15, one_red.FRESH) else 3
        fresh = tf == one_red.FRESH
        book_tf, tf = tf, (one_red.FRESH_TF if fresh else tf)          # tf from here on: the candle size of the charts
        today = now_ist().date()
        if book_tf in (5, 15, one_red.FRESH):
            sig = one_red.signal_of(st, book_tf)
            u = one_red.book(st, me["id"], book_tf)           # that book's own trade and setup
            watch = sig.get("watch") if sig.get("day") == today.isoformat() else None
        else:
            sig, watch = None, None
        out = one_red.chart(u, one_red_runner, today, tf, watch)
        out["source"] = "ticks"
        # the person's own data source (owner: "jab angel one karu toh angel one ka aye"): the day's candles from Sahi or Angel One, with the
        # live ticks moving the newest candle (the history is refreshed in the background: the page never waits for it)
        sahi = data_source.source_of(me["id"]) == data_source.SAHI
        if out["call"]:
            tok = out["call"]["token"]
            got = one_red.history_now(("call", sahi, tok, tf, today), (lambda: one_red.sahi_candles(engine, tok, tf, today)) if sahi
                                      else (lambda: one_red.angel_candles(getattr(engine, "angel", None), tok, tf, today)))
            out["source"] = "Sahi" if sahi else "Angel One"
            out["candles"] = one_red.merge_live(got or [], out["candles"], out.get("ltp"))
        # NIFTY's own chart with the trade's lines (entry with lots, the trailing stop, the next level) or the setup's lines
        live_n = one_red.candles(one_red_runner.feed.builder.minutes(one_red.TOKEN), today, tf) if one_red_runner is not None else []
        hist = one_red.history_now(("nifty", sahi, tf, today), (lambda: one_red.sahi_index_candles(engine, tf, today)) if sahi
                                   else (lambda: one_red.angel_candles(getattr(engine, "angel", None), one_red.TOKEN, tf, today, exch="NSE")))
        out["nifty"] = {"candles": one_red.merge_live(hist or [], live_n, one_red_runner.ltp() if one_red_runner is not None else None),
                        "lines": one_red.fresh_nifty_lines(sig, u, one_red_runner, today) if fresh else one_red.nifty_lines(st, u, today)}
        out["lines"] = one_red.fresh_call_lines(u) if fresh else one_red.call_lines(st, u, out.get("ltp"), today, sig)
        out["tf"] = book_tf
        return fast_json.response(out)


@app.post("/api/one-red/settings")
async def one_red_settings(body: OneRedSettings, request: Request):
    from app import one_red
    from app.paper_trading.engine import now_ist
    me = _logged_in(request)
    async with _one_red_lock():
        st = one_red.load_state()
        u = one_red.user_state(st, me["id"])
        now = now_ist()
        if body.capital is not None:
            if not 100_000 <= body.capital <= 1_000_000_000:
                raise HTTPException(400, "capital must be between Rs 1 lakh and Rs 100 crore")
            u["capital"] = round(body.capital)
            one_red.note(u, f"capital set to Rs {u['capital']:,.0f}", now)
        if body.risk_pct is not None:
            if not 0.1 <= body.risk_pct <= 5:
                raise HTTPException(400, "risk must be between 0.1% and 5% of the capital")
            u["risk_pct"] = round(body.risk_pct, 2)
            one_red.note(u, f"risk set to {u['risk_pct']:g}% of the capital (Rs {u['capital'] * u['risk_pct'] / 100:,.0f} a trade)", now)
        if body.enabled is not None and body.enabled != u["enabled"]:
            u["enabled"] = body.enabled
            one_red.note(u, "switched ON (paper)" if body.enabled else "switched OFF: no new entry; an open trade is still managed", now)
        one_red.save_state(st)
        cmp = one_red.compare(st, me["id"], one_red_runner, now.date())
        return fast_json.response({**one_red.view(st, u, one_red_runner, now.date()), "compare": cmp})


def _rsi_ha_lock():
    return rsi_ha_runner.lock if rsi_ha_runner is not None else asyncio.Lock()


@app.get("/api/rsi-ha")
async def rsi_ha_view(request: Request):
    """RSI Reversal · Heikin Ashi (owner, 24 Dec 2026): the CALL / PUT setups, the person's paper trade and history. fast_json."""
    from app import rsi_ha
    from app.paper_trading.engine import now_ist
    me = _logged_in(request)
    async with _rsi_ha_lock():
        st = rsi_ha.load_state()
        new = me["id"] not in st.get("users", {})
        u = rsi_ha.user_state(st, me["id"])
        if new:
            rsi_ha.save_state(st)                          # on from the first look (paper)
        return fast_json.response(rsi_ha.view(st, u, rsi_ha_runner, now_ist().date()))


@app.get("/api/rsi-ha/chart")
async def rsi_ha_chart(request: Request):
    """NIFTY 3-minute Heikin Ashi (bodies only), RSI(28) and the setup's or the trade's levels."""
    from app import rsi_ha
    from app.paper_trading.engine import now_ist
    me = _logged_in(request)
    async with _rsi_ha_lock():
        st = rsi_ha.load_state()
        u = rsi_ha.user_state(st, me["id"])
        return fast_json.response(rsi_ha.chart(st, u, rsi_ha_runner, now_ist().date()))


@app.get("/api/rsi-ha/option")
async def rsi_ha_option(request: Request, side: str = "CE"):
    """The ATM call's or put's own 3-minute premium chart as Heikin Ashi bodies, where its setup is read (owner, 24 Dec 2026: "option ke chart
    me dikhna chahiye wah setup fir entry plan hogi"): the signal's candles, RSI(28) and the setup's or the trade's lines."""
    from app import rsi_ha
    from app.paper_trading.engine import now_ist
    me = _logged_in(request)
    side = "PE" if side.upper() == "PE" else "CE"
    async with _rsi_ha_lock():
        st = rsi_ha.load_state()
        u = rsi_ha.user_state(st, me["id"])
        return fast_json.response(rsi_ha.option_chart(st, u, rsi_ha_runner, side, now_ist()))


@app.post("/api/rsi-ha/settings")
async def rsi_ha_settings(body: OneRedSettings, request: Request):
    from app import rsi_ha
    from app.paper_trading.engine import now_ist
    me = _logged_in(request)
    async with _rsi_ha_lock():
        st = rsi_ha.load_state()
        u = rsi_ha.user_state(st, me["id"])
        now = now_ist()
        if body.capital is not None:
            if not 100_000 <= body.capital <= 1_000_000_000:
                raise HTTPException(400, "capital must be between Rs 1 lakh and Rs 100 crore")
            u["capital"] = round(body.capital)
            rsi_ha.note(u, f"capital set to Rs {u['capital']:,.0f}", now)
        if body.risk_pct is not None:
            if not 0.1 <= body.risk_pct <= 5:
                raise HTTPException(400, "risk must be between 0.1% and 5% of the capital")
            u["risk_pct"] = round(body.risk_pct, 2)
            rsi_ha.note(u, f"risk set to {u['risk_pct']:g}% of the capital", now)
        if body.enabled is not None and body.enabled != u["enabled"]:
            u["enabled"] = body.enabled
            rsi_ha.note(u, "switched ON (paper)" if body.enabled else "switched OFF: no new entry; an open trade is still managed", now)
        rsi_ha.save_state(st)
        return fast_json.response(rsi_ha.view(st, u, rsi_ha_runner, now.date()))


@app.get("/api/auto-picks")
async def auto_picks_view(request: Request):
    """Auto stocks (owner, 8 Dec 2026): today's scanner-rule result and the owner's Auto stocks with their paper position."""
    from app import auto_picks
    me = _logged_in(request)
    is_owner = authz.is_owner(me)
    owner = me["id"] if is_owner else auto_picks.owner_id()
    st = auto_picks.load_state()
    if is_owner and auto_picks.adopt(engine, owner, st, set()):       # auto stocks left under the old owner file's account: moved now, no scan needed
        auto_picks.save_state(st)
    items = _auto_items(owner)
    used = sum(i["margin"] for i in items)
    return {"enabled": st.get("enabled", True), "ran_at": st.get("ran_at"), "source": st.get("source"), "sectors": st.get("sectors", []),
            "leading": st.get("leading"), "rotation_as_of": st.get("rotation_as_of"),
            "strong": st.get("strong", []), "universe": st.get("universe"), "picks": st.get("picks", []), "near": st.get("near", []),
            "failed": st.get("failed", []), "log": st.get("log", [])[:60], "items": items, "margin_used": round(used),
            "pnl": auto_picks.pnl_summary(st, items), "can_manage": is_owner,
            "caps": _auto_caps(), "report_link": f"/r/auto-stocks/{auto_picks.report_token()}.pdf"}


def _logged_in(request: Request) -> dict:
    u = getattr(request.state, "user", None)
    if u is None:
        raise HTTPException(401, "Log in first.")
    return u


def _auto_ids() -> set[str]:
    from app import auto_picks
    owner = auto_picks.owner_id()
    return {i.id for i in auto_picks.auto_instruments(engine, owner)} if owner else set()


# Every user sees the owner's Auto Stocks, read only (owner, 14 Dec 2026: 'wah sab me aana chahiye'): the same Top Bottom dashboard, only the
# auto instruments, nothing that changes them.
@app.get("/api/auto-picks/overview")
async def auto_picks_overview(request: Request):
    from app import auto_picks
    _logged_in(request)
    ids = _auto_ids()
    out = engine.overview(owner=auto_picks.owner_id())
    out["items"] = [i for i in out["items"] if i["instrument"]["id"] in ids]
    out["angelone_configured"], out["timeframes"] = True, []
    return fast_json.response(out)


@app.get("/api/auto-picks/instruments/{instrument_id}")
async def auto_picks_instrument(instrument_id: str, request: Request):
    _logged_in(request)
    if instrument_id not in _auto_ids():
        raise HTTPException(404, "Not an Auto Stock")
    snap = engine.snapshots.get(instrument_id)
    if snap is None:
        raise HTTPException(503, engine.errors.get(instrument_id, "Not evaluated yet"))
    return fast_json.cached_response("snap:" + instrument_id, snap)


@app.get("/api/auto-picks/journal")
async def auto_picks_journal(request: Request, limit: int = 300):
    from app import auto_picks
    _logged_in(request)
    ids = _auto_ids()
    return [e for e in engine.journal(5000, owner=auto_picks.owner_id()) if e.get("instrument_id") in ids][:max(1, min(limit, 5000))]


def _auto_items(owner: str) -> list[dict]:
    from app import auto_picks
    items, st = [], auto_picks.load_state()
    for inst in auto_picks.auto_instruments(engine, owner):
        snap = engine.snapshots.get(inst.id) or {}
        margin = float(snap.get("ltp") or 0) * (inst.quantity or 0) * auto_picks.MARGIN_RATE
        items.append({"id": inst.id, "symbol": inst.symbol, "contract": inst.trading_symbol, "lots": inst.lots, "lot_size": inst.lot_size,
                      "added_at": inst.added_at, "ltp": snap.get("ltp"), "position": snap.get("position"), "margin": round(margin),
                      **{k: v for k, v in auto_picks.item_pnl(st, inst, snap).items() if k != "done"}})
    return items


def _auto_caps() -> dict:
    from app import auto_picks
    return {"capital": auto_picks.CAPITAL, "margin": auto_picks.MARGIN_CAP, "risk": auto_picks.RISK_CAP, "band_pct": auto_picks.BAND_PCT,
            "rsi": auto_picks.RSI_BUY, "fresh": auto_picks.FRESH_SESSIONS, "run_after": auto_picks.RUN_AFTER.strftime("%H:%M")}


async def _auto_pdf(owner: str):
    from fastapi.responses import Response
    from app import auto_picks, auto_report
    st, items = auto_picks.load_state(), _auto_items(owner)
    pdf = await asyncio.to_thread(auto_report.build, st, items, {**_auto_caps(), "pnl": auto_picks.pnl_summary(st, items)})
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": 'inline; filename="Auto_Stocks.pdf"', "Cache-Control": "no-store",
                                                               "X-Robots-Tag": "noindex"})


@app.get("/api/auto-picks/report.pdf")
async def auto_picks_report(request: Request):
    """The one Auto Stocks PDF, built fresh from the latest scan on every open (owner, 8 Dec 2026: 'roj ussi link me update hua kare')."""
    return await _auto_pdf(_owner_only(request))


@app.get("/r/auto-stocks/{token}.pdf")
async def auto_picks_report_link(token: str):
    """The same PDF without a login (owner, 8 Dec 2026: 'login wale ko hatao'): only with the secret code of the link; anything else is a 404."""
    import hmac
    from app import auto_picks
    owner = auto_picks.owner_id()
    if owner is None or not hmac.compare_digest(token.encode(), auto_picks.report_token().encode()):
        raise HTTPException(404, "Not found")
    return await _auto_pdf(owner)


class AutoEnabled(BaseModel):
    enabled: bool


@app.put("/api/auto-picks/enabled")
async def auto_picks_enabled(body: AutoEnabled, request: Request):
    """Off: no stock is added or removed (open ones run on as they are)."""
    from app import auto_picks
    _owner_only(request)
    st = auto_picks.load_state()
    st["enabled"] = body.enabled
    auto_picks._log(st, "switched " + ("ON" if body.enabled else "OFF"))
    auto_picks.save_state(st)
    return {"enabled": body.enabled}


@app.delete("/api/instruments/{instrument_id}")
async def remove_instrument(instrument_id: str, request: Request):
    if not engine.remove(instrument_id, owner=_owner(request)):
        raise HTTPException(404, "Instrument not found")
    return {"ok": True}


@app.post("/api/refresh")
async def refresh(request: Request):
    owner = _owner(request)
    for inst in [i for i in list(engine.instruments.values()) if i.owner == owner]:      # only your own instruments
        await engine.refresh_one(inst)
    return {"ok": True}
