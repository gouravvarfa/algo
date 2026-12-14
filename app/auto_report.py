"""The ONE Auto Stocks PDF: 'Best stocks: Top Bottom BUY' (owner, 8 Dec 2026: 'pdf direct connect ... roj ussi link me update hua kare',
'bus ek hi pdf rahe', and via the scanner: 'algo wale ko apna jo pdf banaya tha esa banana hai'). Same layout and Hinglish as the scanner's
TopBottom_Best_Stocks PDF: header, a summary box (Ready / watchlist), 'Rule kya hai', one table per strong sector (leading first) with
'Kya baaki hai' per stock, then the algo's own paper Auto stocks and a note. Built fresh from the latest scan on every open
(GET /api/auto-picks/report.pdf, /r/auto-stocks/<code>.pdf). Read only."""
from __future__ import annotations

import datetime as dt
import io
import os

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

_FONTS = [("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
          ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/seguisb.ttf")]
UI, UISB, RUPEE = "Helvetica", "Helvetica-Bold", "Rs "
for _r, _b in _FONTS:                                   # a font with the rupee sign when the machine has one (the server: DejaVu)
    if os.path.exists(_r) and os.path.exists(_b):
        try:
            pdfmetrics.registerFont(TTFont("UI", _r))
            pdfmetrics.registerFont(TTFont("UISB", _b))
            UI, UISB, RUPEE = "UI", "UISB", "₹"
        except Exception:
            pass
        break

INK, MUTED, LINE = colors.HexColor("#1a2233"), colors.HexColor("#6b7280"), colors.HexColor("#e5e7eb")
NAVY, GOLD, NAVY_SUB, RULE = colors.HexColor("#0f1f3a"), colors.HexColor("#c19a5b"), colors.HexColor("#a9b6cc"), colors.HexColor("#273c63")
GREEN = colors.HexColor("#15803d")
SOFT, GREENBG, AMBERBG = colors.HexColor("#f3f6fa"), colors.HexColor("#ecfdf3"), colors.HexColor("#fff8eb")
CHART = "https://www.tradingview.com/chart/?symbol=NSE:{}"
NAMES = {"psu_bank": "PSU Bank", "bank": "Banking", "fin_service": "Financial Services", "pvt_bank": "Private Bank", "pharma": "Pharma",
         "it": "IT", "auto": "Auto", "fmcg": "FMCG", "metal": "Metal", "energy": "Energy", "realty": "Realty", "media": "Media",
         "infra": "Infrastructure", "pse": "PSE", "cpse": "CPSE", "capital_markets": "Capital Market", "chemicals": "Chemicals",
         "consumer_durables": "Consumer Durables", "defence": "Defence", "oil_gas": "Oil & Gas", "healthcare": "Healthcare"}


def _st(name, size=9.5, font=None, color=INK, lead=None, **kw):
    return ParagraphStyle(name, fontName=font or UI, fontSize=size, leading=lead or size * 1.38, textColor=color, **kw)


H1, SUB, H2 = _st("h1", 20, UISB), _st("sub", 9.5, color=MUTED), _st("h2", 13, UISB, spaceBefore=4)
BODY, SMALL, CELL, CELLB, EYE = _st("b", 9.5), _st("s", 8.3, color=MUTED), _st("c", 8.6), _st("cb", 8.8, UISB), _st("eye", 8, UISB, GREEN)


def _esc(x) -> str:
    return str(x).replace("₹", RUPEE).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _b(t) -> str:
    return f"<font name='{UISB}'>{t}</font>"


def rs(v) -> str:
    return "—" if v is None else f"{RUPEE}{float(v):,.2f}"


def _d(s) -> str:
    try:
        return dt.date.fromisoformat(str(s)[:10]).strftime("%d %b").lstrip("0")
    except ValueError:
        return str(s)


def _chart(sym: str) -> str:
    """The stock's name opens its daily chart (owner, 8 Dec 2026: 'pdf se stock ke chart bhi open hojaye')."""
    return f"<link href='{CHART.format(_esc(sym).replace('&amp;', '_'))}' color='#1f2937'>{_b(_esc(sym))}</link>"


def _pnl(v: float) -> str:
    return f"<font color='{'#15803d' if v >= 0 else '#b91c1c'}'>{'+' if v >= 0 else '-'}{RUPEE}{abs(v):,.0f}</font>"


def verdict(r: dict) -> tuple[str, str]:
    """(text, kind) kind: ready / wait / no / done (the scanner's words)."""
    w = r.get("weekly_rsi")
    if r.get("state") == "BUY":
        return f"Signal ho chuka: {_d(r.get('since'))} ko BUY ({rs(r.get('entry'))} ke upar close). Naya setup nahi.", "done"
    if r.get("point") is None:
        return "BUY point nahi bana abhi.", "no"
    dist, days, miss = r.get("distance_pct"), r.get("days") or 0, []
    if dist is None or dist > 3 or dist < 0:
        miss.append(f"Point se {dist:.2f}% door, 3% ke andar aana hai" if dist is not None and dist > 3 else "Close point ke upar ja chuka")
    if days < 5:
        miss.append(f"SELL side par {days} session, 5 chahiye ({5 - days} aur)")
    if w is None or w <= 60:
        miss.append(f"Weekly RSI {w or 0:.1f}, 60 ke upar chahiye")
    if not r.get("fno"):
        miss.append("F&amp;O stock nahi (algo isse nahi lega)")
    if not miss:
        return f"Ready: {rs(r.get('point'))} ke upar daily close par BUY.", "ready"
    near = dist is not None and 0 <= dist <= 5 and r.get("fno") and w is not None and w > 60
    return "; ".join(miss) + ".", "wait" if near else "no"


def _table(rows: list[dict]):
    head = ["STOCK", "CLOSE", "BUY POINT", "DIST.", "W-RSI", "KYA BAAKI HAI", "ALGO JAANCH"]
    data = [[Paragraph(h, _st("th", 7, UISB, MUTED)) for h in head]]
    fills = []
    for i, r in enumerate(rows, start=1):
        text, kind = verdict(r)
        name = _chart(r["symbol"]) + ("" if r.get("fno") else "  <font color='#6b7280' size='7'>(cash)</font>")
        rec = f"<font color='#6b7280' size='7'>{r.get('hits')}/{r.get('years')} saal sector se aage</font>"
        if r.get("dup"):
            rec += "<font color='#6b7280' size='7'> · upar bhi hai</font>"
        dist = "—" if r.get("distance_pct") is None else f"{r['distance_pct']:.2f}%"
        w = r.get("weekly_rsi")
        col = {"ready": "#15803d", "wait": "#b45309", "done": "#1d4ed8", "no": "#6b7280"}[kind]
        rs_, bt = r.get("rs") or {}, r.get("bt") or {}
        chk = []
        if rs_:
            chk.append(f"<font color='{'#15803d' if rs_.get('ok') else '#b42318'}'>Nifty {'aage' if rs_.get('ok') else 'se peeche'}</font>")
        if bt:
            chk.append(f"<font color='{'#15803d' if bt.get('ok') else '#b42318'}'>Backtest {'pass' if bt.get('ok') else 'fail'}</font>"
                       f"<font color='#6b7280' size='6.5'> PF {bt.get('pf')} · DD {bt.get('max_dd_pct')}%</font>")
        data.append([Paragraph(f"{name}<br/>{rec}", CELL), Paragraph(rs(r.get("close")), CELL), Paragraph(rs(r.get("point")), CELL),
                     Paragraph(dist, CELL), Paragraph(f"<font color='{'#15803d' if w and w > 60 else '#6b7280'}'>{'—' if w is None else f'{w:.1f}'}</font>", CELL),
                     Paragraph(f"<font color='{col}'>{text}</font>", CELL), Paragraph("<br/>".join(chk) or "—", _st("ck", 7.6))])
        if kind == "wait":
            fills.append(("BACKGROUND", (0, i), (-1, i), AMBERBG))
        if kind == "ready":
            fills.append(("BACKGROUND", (0, i), (-1, i), GREENBG))
    t = Table(data, colWidths=[31 * mm, 22 * mm, 21 * mm, 13 * mm, 12 * mm, 51 * mm, 30 * mm], repeatRows=1)
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LINEBELOW", (0, 1), (-1, -1), 0.5, LINE), ("LINEBELOW", (0, 0), (-1, 0), 1.2, INK),
                           ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("LEFTPADDING", (0, 0), (-1, -1), 4),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 4)] + fills))
    return t


def _box(flow, bg=SOFT, border=LINE):
    t = Table([[flow]], colWidths=[180 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), bg), ("LINEBEFORE", (0, 0), (0, -1), 3, border), ("LEFTPADDING", (0, 0), (-1, -1), 12),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 10)]))
    return t


def _eyebrow(text: str):
    """The weekly report's gold '—— LABEL' above a section title."""
    return Paragraph(f"<font color='#c19a5b'>———&nbsp;&nbsp;{'&nbsp;'.join(text.upper())}</font>", _st("ey", 7.5, UISB))


def build(st: dict, items: list[dict], caps: dict) -> bytes:
    from reportlab.platypus import BaseDocTemplate, Frame, NextPageTemplate, PageBreak, PageTemplate
    best = st.get("best") or []
    sec_rsi = {x["key"]: x for x in st.get("sectors") or []}
    leading = st.get("leading")
    as_of_raw = (st.get("rotation") or {}).get("as_of") or st.get("rotation_as_of")
    as_of = dt.date.fromisoformat(as_of_raw).strftime("%d %b %Y").lstrip("0") if as_of_raw else "—"
    scan_at = (st.get("ran_at") or "abhi nahi").replace("T", " ")
    rows_all = [r for s in best for r in s["rows"] if not r.get("dup")]
    ready = [r for r in rows_all if verdict(r)[1] == "ready"]
    wait = sorted([r for r in rows_all if verdict(r)[1] == "wait"], key=lambda r: r["distance_pct"])
    lead_name = NAMES.get(leading, leading or "—")
    lead_now = next((s.get("now") or {} for s in best if s["key"] == leading), {})
    W = 180 * mm

    # ---- cover (the weekly report's dark page) -------------------------------------------------------------------------------
    white = lambda n, size, font=None, lead=None, color=colors.white: _st(n, size, font or UISB, color, lead)
    kpi = Table([[Paragraph("<font color='#c19a5b' size='7'>L&nbsp;E&nbsp;A&nbsp;D&nbsp;I&nbsp;N&nbsp;G&nbsp;&nbsp;&nbsp;S&nbsp;E&nbsp;C&nbsp;T&nbsp;O&nbsp;R</font><br/>"
                           f"<font size='17'>{_esc(lead_name)}</font><br/><font size='8' color='#a9b6cc'>3 mahine {lead_now.get('m3', 0):+.1f}%</font>", white("k1", 9, lead=19)),
                 Paragraph("<font color='#c19a5b' size='7'>R&nbsp;E&nbsp;A&nbsp;D&nbsp;Y</font><br/>"
                           f"<font size='17'>{len(ready)}</font><br/><font size='8' color='#a9b6cc'>4 rule pass</font>", white("k2", 9, lead=19)),
                 Paragraph("<font color='#c19a5b' size='7'>W&nbsp;A&nbsp;T&nbsp;C&nbsp;H</font><br/>"
                           f"<font size='17'>{len(wait)}</font><br/><font size='8' color='#a9b6cc'>5% ke andar</font>", white("k3", 9, lead=19)),
                 Paragraph("<font color='#c19a5b' size='7'>P&nbsp;A&nbsp;P&nbsp;E&nbsp;R</font><br/>"
                           f"<font size='17'>{len(items)}</font><br/><font size='8' color='#a9b6cc'>Auto stocks</font>", white("k4", 9, lead=19))]],
                colWidths=[W / 4] * 4)
    kpi.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), 0.5, RULE), ("TOPPADDING", (0, 0), (-1, -1), 14), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    story = [Spacer(1, 78 * mm), Paragraph("Best Stocks<br/>Report", white("ct", 36, lead=42)), Spacer(1, 6 * mm),
             Table([[""]], colWidths=[30 * mm], rowHeights=[1.2], hAlign="LEFT", style=[("LINEABOVE", (0, 0), (-1, -1), 1.2, GOLD)]), Spacer(1, 5 * mm),
             Paragraph(f"Top Bottom BUY · strong sectors ke steady leaders<br/>Data: {as_of} ka daily close", white("cs", 13, UI, 18, NAVY_SUB)),
             Spacer(1, 62 * mm), kpi, Spacer(1, 26 * mm),
             Paragraph("Sirf seekhne aur paper trading ke liye. Investment advice nahi, aur kisi stock ko kharidne, bechne ya rakhne ki salah nahi. "
                       "Data: Sahi daily close. Sector list: NSE index constituents. Tareeka aur disclaimer aakhri page par.", white("cd", 7.5, UI, 10, NAVY_SUB)),
             NextPageTemplate("body"), PageBreak()]

    # ---- summary -------------------------------------------------------------------------------------------------------------
    story += [_eyebrow("Aaj"), Paragraph("Best stocks: Top Bottom BUY", _st("h1b", 22, UISB, INK, 27)),
              Paragraph(f"Data: {as_of} ka daily close · Algo scan: {_esc(scan_at)} IST · Leading sector: {_esc(lead_name)}", SUB), Spacer(1, 10)]
    if ready:
        summary = "Ready stocks: " + ", ".join(f"{_chart(r['symbol'])} ({r['distance_pct']:.2f}%)" for r in ready) + "."
    elif best:
        summary = (f"{_b('Aaj koi best stock BUY rule poora nahi kar raha.')} Leading sector aur strong sectors, dono me se koi stock abhi "
                   "4 sharte ek saath pass nahi karta.")
    else:
        summary = f"{_b('Scan chal raha hai.')} Thodi der mein yeh report pichhle daily close ki list ke saath bharegi."
    lines = [Paragraph(summary, BODY)]
    if wait:
        lines += [Spacer(1, 4), Paragraph(f"{_b('Sabse paas (watchlist):')} " + "; ".join(
            f"{_chart(r['symbol'])} {r['distance_pct']:.2f}% neeche, BUY point {rs(r['point'])}" + (f", {5 - (r.get('days') or 0)} session aur" if (r.get('days') or 0) < 5 else "")
            for r in wait) + ".", BODY)]
    story += [_box(lines, GREENBG if ready else AMBERBG, GREEN if ready else GOLD), Spacer(1, 14)]

    story += [_eyebrow("Rule"), Paragraph("Rule kya hai", H2), Spacer(1, 3)]
    for n, t in enumerate([
            "Kaunse stocks: leading sector (3 mahine ka sabse zyada return) ke top 5 steady leaders. Steady leader = jis saal sector market se aage "
            "raha, us saal yeh stock sector se bhi aage raha, sabse zyada baar.",
            "Fallback: leading sector me koi stock tayyar nahi, toh strong sectors (index RSI daily, weekly, monthly teeno 60 ke upar) ke top 5.",
            "BUY setup: system SELL par hai, price BUY point (latest Top) se 0-3% neeche, SELL side par kam se kam 5 session, weekly RSI 60 ke upar.",
            "Entry: BUY point ke upar daily close par. Sirf BUY, sirf F&amp;O stocks."], 1):
        story += [Table([[Paragraph(f"<font color='#c19a5b'>{n:02d}</font>", _st(f"n{n}", 11, UISB)), Paragraph(t, BODY)]], colWidths=[12 * mm, W - 12 * mm],
                        style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE), ("TOPPADDING", (0, 0), (-1, -1), 4),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("LEFTPADDING", (0, 0), (-1, -1), 0)])]
    story += [Spacer(1, 4), Paragraph("Algo jaanch (sirf jaankari, kisi stock ko table se nahi chhupati): Nifty se 3 aur 6 mahine aage, aur stock ka apna "
                                      "4 saal ka Only-BUY backtest (close ke daam par).", SMALL), Spacer(1, 4),
              Paragraph(f"{_b('Algo ka paper rule:')} leading aur har strong sector ke top 10 steady leaders (sirf F&amp;O) mein se jo stock backtest pass kare "
                        "aur Nifty se aage ho, woh paper mein judta hai, signal aaya ho ya na aaya ho. Entry Top Bottom ka agla BUY khud leta hai. Margin 20 lakh tak; "
                        "bhar jaye toh 10+ session se bina BUY wala kamzor stock hi badalta hai; lagatar 3 loss par stock 60 din ke liye bahar.", SMALL), Spacer(1, 6)]

    # ---- sectors -------------------------------------------------------------------------------------------------------------
    story += [Spacer(1, 10), _eyebrow("Sectors"), Paragraph("Sector by sector", _st("h1c", 22, UISB, INK, 27)),
              Paragraph("Har sector ke top 5 steady leaders, leading sector pehle. Stock ke naam par click: chart.", SUB), Spacer(1, 8)]
    for n, s in enumerate(best):
        now_, rsi = s.get("now") or {}, sec_rsi.get(s["key"]) or {}
        tag = "Leading sector" if s["key"] == leading else "Strong sector (fallback)"
        meta = f"3 mahine {now_.get('m3', 0):+.1f}% · 6 mahine {(now_.get('m6') or 0):+.1f}%"
        if rsi.get("d") is not None:
            meta += f" · Index RSI D/W/M {rsi['d']:.0f} / {rsi['w']:.0f} / {rsi['m']:.0f}"
        badge = Table([[Paragraph(f"<font color='#15803d'>{'LEADING' if s['key'] == leading else 'STRONG'}</font>", _st(f"bd{n}", 7.5, UISB, alignment=1))]],
                      colWidths=[24 * mm], style=[("BACKGROUND", (0, 0), (-1, -1), GREENBG), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)])
        head = Table([[Paragraph(f"{_esc(NAMES.get(s['key'], s['key']))} <font size='8.5' color='#6b7280'>· {tag}</font>", H2), badge]],
                     colWidths=[W - 26 * mm, 26 * mm], style=[("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0)])
        story.append(KeepTogether([head, Paragraph(meta, SMALL), Spacer(1, 4), _table(s["rows"]), Spacer(1, 14)]))

    # ---- the algo's paper stocks ---------------------------------------------------------------------------------------------
    data = [[Paragraph(h, _st("th2", 7, UISB, MUTED)) for h in ["STOCK", "CONTRACT", "LOT", "LTP", "PAPER POSITION", "MARGIN", "P&amp;L"]]]
    for i in items:
        pos = i.get("position") or {}
        data.append([Paragraph(_chart(i["symbol"]), CELL), Paragraph(_esc(i.get("contract") or ""), _st("ct2", 7.8)),
                     Paragraph(f"{i.get('lots')} × {i.get('lot_size')}", CELL), Paragraph(rs(i.get("ltp")), CELL),
                     Paragraph(f"<font color='#15803d'>BUY @ {rs(pos.get('entry_price'))}</font>" if pos else "<font color='#1d4ed8'>agle BUY ka intezaar</font>", CELL),
                     Paragraph(f"{RUPEE}{(i.get('margin') or 0) / 1e5:.2f} L", CELL),
                     Paragraph(_pnl((i.get("realized") or 0) + (i.get("unrealized") or 0)), CELL)])
    if len(data) > 1:
        t = Table(data, colWidths=[26 * mm, 44 * mm, 18 * mm, 22 * mm, 32 * mm, 18 * mm, 20 * mm])
        t.setStyle(TableStyle([("LINEBELOW", (0, 1), (-1, -1), 0.5, LINE), ("LINEBELOW", (0, 0), (-1, 0), 1.2, INK), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                               ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("LEFTPADDING", (0, 0), (-1, -1), 4)]))
        used = sum(i.get("margin") or 0 for i in items)
        story.append(KeepTogether([_eyebrow("Paper"), Paragraph("Algo mein chal rahe Auto stocks", H2),
                                   Paragraph(f"Sirf BUY, 1 lot, Real order nahi. Margin {RUPEE}{used / 1e5:.2f} / {caps['margin'] / 1e5:.0f} lakh. "
                                             f"Kul P&amp;L (auto banne ke baad se, hataye gaye stock bhi): {_pnl((caps.get('pnl') or {}).get('total') or 0)}.", SMALL),
                                   Spacer(1, 4), t, Spacer(1, 14)]))

    # ---- method --------------------------------------------------------------------------------------------------------------
    story += [PageBreak(), _eyebrow("Method"), Paragraph("Notes on the numbers", _st("h1d", 22, UISB, INK, 27)),
              Paragraph(f"Sahi daily close {as_of} tak. Sector list: NSE.", SUB), Spacer(1, 8)]
    for h, b in [("Data", f"Close, BUY point aur weekly RSI {as_of} ke daily close se hain (algo ka hi Top Bottom engine). Aaj ka live price shaamil nahi."),
                 ("Steady leaders", "Scanner ki rotation (2010 se) se; woh 7 din se purani ho toh algo khud Sahi ke data se 2017 se ginta hai. Private Bank strong ho sakta hai par Banking ke andar gina jaata hai."),
                 ("Algo jaanch", "Nifty se aage = 3 aur 6 mahine dono mein Nifty 50 se zyada return aur badhat badh rahi ho. Backtest = 4 saal, sirf BUY, close ke daam "
                                 "par; pass = 4+ trades, kul profit, profit factor 1.3+, sabse buri girawat 25% ya kam."),
                 ("Paper", f"Har trading din {caps.get('run_after', '16:00')} IST ke baad apne aap update. Paper mein 1 lot future, sirf BUY; Real order nahi.")]:
        story += [Paragraph(h, _st("mh", 10.5, UISB, INK, 15)), Paragraph(b, BODY), Spacer(1, 6)]
    story += [Spacer(1, 8), _eyebrow("Disclaimer"), Paragraph("Important information", _st("h1e", 20, UISB, INK, 25)), Spacer(1, 4)]
    for h, b in [("Purpose.", "Algo app ne apne aap banaya, sirf seekhne aur paper trading ke liye."),
                 ("Not a recommendation.", "Yahan kuch bhi kisi security ko kharidne, bechne ya rakhne ki salah nahi hai, na investment, trading, tax ya legal advice."),
                 ("Not a SEBI research report.", "Yeh SEBI (Research Analysts) ya (Investment Advisers) Regulations ke tahat research report ya advice nahi hai."),
                 ("Market risk.", "Securities market mein nivesh market risk ke adheen hai. Pichhla performance ya backtest aage ka nateeja nahi batata."),
                 ("Data and method.", "Sahi price data aur NSE index list se apne aap bana; isme deri, kami ya galti ho sakti hai. Chart link TradingView kholte hain.")]:
        story += [Paragraph(f"{_b(h)} <font color='#6b7280'>{b}</font>", _st("dc", 8.5, lead=12, spaceAfter=5))]

    def cover(c, d):
        c.saveState()
        c.setFillColor(NAVY)
        c.rect(0, 0, A4[0], A4[1], stroke=0, fill=1)
        c.setFont(UISB, 7.5)
        c.setFillColor(GOLD)
        c.drawString(15 * mm, A4[1] - 22 * mm, "A L G O   A P P   ·   A U T O   S T O C K S")
        c.setFillColor(NAVY_SUB)
        c.drawRightString(A4[0] - 15 * mm, A4[1] - 22 * mm, "D A I L Y")
        c.restoreState()

    def body(c, d):
        c.saveState()
        c.setFont(UISB, 7)
        c.setFillColor(INK)
        c.drawString(15 * mm, A4[1] - 12 * mm, "B E S T   S T O C K S   R E P O R T")
        c.setFillColor(MUTED)
        c.drawString(70 * mm, A4[1] - 12 * mm, f"DATA {as_of.upper()}")
        c.setStrokeColor(LINE)
        c.setLineWidth(0.6)
        c.line(15 * mm, A4[1] - 15 * mm, A4[0] - 15 * mm, A4[1] - 15 * mm)
        c.line(15 * mm, 14 * mm, A4[0] - 15 * mm, 14 * mm)
        c.setFont(UI, 7)
        c.drawString(15 * mm, 9 * mm, "Algo app · Sirf seekhne aur paper trading ke liye, investment advice nahi")
        c.setFont(UISB, 7.5)
        c.setFillColor(INK)
        c.drawRightString(A4[0] - 15 * mm, 9 * mm, f"{d.page:02d}")
        c.restoreState()

    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=A4, title="Best Stocks Report", author="Algo app")
    doc.addPageTemplates([PageTemplate("cover", [Frame(15 * mm, 15 * mm, W, A4[1] - 30 * mm, id="c")], onPage=cover),
                          PageTemplate("body", [Frame(15 * mm, 18 * mm, W, A4[1] - 38 * mm, id="b")], onPage=body)])
    doc.build(story)
    return buf.getvalue()
