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

INK, MUTED, LINE = colors.HexColor("#1f2937"), colors.HexColor("#6b7280"), colors.HexColor("#e5e7eb")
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
    head = ["Stock", "Close", "BUY point", "Distance", "Weekly RSI", "Kya baaki hai"]
    data = [[Paragraph(h, _st("th", 7.8, UISB, MUTED)) for h in head]]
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
        data.append([Paragraph(f"{name}<br/>{rec}", CELLB), Paragraph(rs(r.get("close")), CELL), Paragraph(rs(r.get("point")), CELL),
                     Paragraph(dist, CELL), Paragraph(f"<font color='{'#15803d' if w and w > 60 else '#6b7280'}'>{'—' if w is None else f'{w:.1f}'}</font>", CELL),
                     Paragraph(f"<font color='{col}'>{text}</font>", CELL)])
        if kind == "wait":
            fills.append(("BACKGROUND", (0, i), (-1, i), AMBERBG))
        if kind == "ready":
            fills.append(("BACKGROUND", (0, i), (-1, i), GREENBG))
    t = Table(data, colWidths=[33 * mm, 21 * mm, 21 * mm, 17 * mm, 17 * mm, 71 * mm], repeatRows=1)
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE), ("BACKGROUND", (0, 0), (-1, 0), SOFT),
                           ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("LEFTPADDING", (0, 0), (-1, -1), 5),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 5)] + fills))
    return t


def _box(flow, bg=SOFT, border=LINE):
    t = Table([[flow]], colWidths=[180 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), bg), ("BOX", (0, 0), (-1, -1), 0.6, border), ("LEFTPADDING", (0, 0), (-1, -1), 10),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 9)]))
    return t


def build(st: dict, items: list[dict], caps: dict) -> bytes:
    best = st.get("best") or []
    sec_rsi = {x["key"]: x for x in st.get("sectors") or []}
    leading = st.get("leading")
    as_of_raw = (st.get("rotation") or {}).get("as_of") or st.get("rotation_as_of")
    as_of = dt.date.fromisoformat(as_of_raw).strftime("%d %b %Y").lstrip("0") if as_of_raw else "—"
    scan_at = (st.get("ran_at") or "abhi nahi").replace("T", " ")
    story = [Paragraph("TOP BOTTOM · BEST STOCKS", EYE), Paragraph("Best stocks: Top Bottom BUY", H1),
             Paragraph(f"Data: {as_of} ka daily close · Algo scan: {_esc(scan_at)} IST · Leading sector: {_esc(NAMES.get(leading, leading or '—'))}", SUB),
             Spacer(1, 8)]

    rows_all = [r for s in best for r in s["rows"] if not r.get("dup")]
    ready = [r for r in rows_all if verdict(r)[1] == "ready"]
    wait = sorted([r for r in rows_all if verdict(r)[1] == "wait"], key=lambda r: r["distance_pct"])
    if ready:
        summary = "Ready stocks: " + ", ".join(f"{_chart(r['symbol'])} ({r['distance_pct']:.2f}%)" for r in ready) + "."
    elif best:
        summary = (f"{_b('Aaj koi best stock BUY rule poora nahi kar raha.')} Strong sectors ke top 5 steady leaders me se koi stock abhi "
                   "4 sharte ek saath pass nahi karta.")
    else:
        summary = (f"{_b('Best stocks ki list agle scan mein banegi.')} Har trading din {caps.get('run_after', '19:30')} IST ke baad yeh list "
                   "apne aap update hoti hai.")
    lines = [Paragraph(summary, BODY)]
    if wait:
        lines += [Spacer(1, 4), Paragraph(f"{_b('Sabse paas (watchlist):')} " + "; ".join(
            f"{_chart(r['symbol'])} {r['distance_pct']:.2f}% neeche, BUY point {rs(r['point'])}" + (f", {5 - (r.get('days') or 0)} session aur" if (r.get('days') or 0) < 5 else "")
            for r in wait) + ".", BODY)]
    story += [_box(lines, GREENBG if ready else AMBERBG, colors.HexColor("#b7e4c7") if ready else colors.HexColor("#f5d9a8")), Spacer(1, 10)]

    story += [Paragraph("Rule kya hai", H2), Spacer(1, 2)]
    for t in [f"{_b('1. Kaunse stocks:')} sirf strong sectors (index RSI daily, weekly, monthly teeno 60 ke upar), leading sector (3 mahine ka sabse zyada "
              "return) pehle. Har sector ke top 5 steady leaders: jis saal sector market se aage raha, us saal yeh stock sector se bhi aage raha, sabse zyada baar.",
              f"{_b('2. BUY setup:')} system SELL par hai, price BUY point (latest Top) se 0-3% neeche, SELL side par kam se kam 5 session, weekly RSI 60 ke upar.",
              f"{_b('3. Entry:')} BUY point ke upar daily close par. Sirf BUY, sirf F&amp;O stocks.",
              f"{_b('4. Algo ki extra jaanch:')} Nifty se 3 aur 6 mahine aage, aur stock ka apna 4 saal ka Only-BUY backtest pass. Pass hone par stock "
              f"Paper mein 1 lot jud jaata hai (signal se pehle bhi), kul margin {RUPEE}{caps['margin'] / 1e5:.0f} lakh tak."]:
        story += [Paragraph(t, BODY), Spacer(1, 2)]
    story.append(Spacer(1, 8))

    for n, s in enumerate(best):
        now_, rsi = s.get("now") or {}, sec_rsi.get(s["key"]) or {}
        tag = "Leading sector" if s["key"] == leading else ("Strong sector" if n else "Strong sector (sabse aage)")
        meta = f"3 mahine {now_.get('m3', 0):+.1f}% · 6 mahine {(now_.get('m6') or 0):+.1f}%"
        if rsi.get("d") is not None:
            meta += f" · Index RSI D {rsi['d']:.0f} / W {rsi['w']:.0f} / M {rsi['m']:.0f}"
        story.append(KeepTogether([Paragraph(f"{_esc(NAMES.get(s['key'], s['key']))} <font size='9' color='#6b7280'>· {tag}</font>", H2),
                                   Paragraph(meta, SMALL), Spacer(1, 4), _table(s["rows"]), Spacer(1, 10)]))

    # the algo's own paper Auto stocks
    data = [[Paragraph(h, _st("th2", 7.8, UISB, MUTED)) for h in ["Stock", "Contract", "Lot", "LTP", "Paper position", "Margin (andaaza)"]]]
    for i in items:
        pos = i.get("position") or {}
        data.append([Paragraph(_chart(i["symbol"]), CELLB), Paragraph(_esc(i.get("contract") or ""), CELL), Paragraph(f"{i.get('lots')} × {i.get('lot_size')}", CELL),
                     Paragraph(rs(i.get("ltp")), CELL),
                     Paragraph(f"<font color='#15803d'>BUY @ {rs(pos.get('entry_price'))}</font>" if pos else "<font color='#1d4ed8'>agle BUY ka intezaar</font>", CELL),
                     Paragraph(f"{RUPEE}{(i.get('margin') or 0) / 1e5:.2f} lakh", CELL)])
    if len(data) > 1:
        t = Table(data, colWidths=[30 * mm, 44 * mm, 20 * mm, 24 * mm, 36 * mm, 26 * mm])
        t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE), ("BACKGROUND", (0, 0), (-1, 0), SOFT), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                               ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
        used = sum(i.get("margin") or 0 for i in items)
        story.append(KeepTogether([Paragraph("Algo mein chal rahe Auto stocks (Paper)", H2),
                                   Paragraph(f"Sirf BUY, 1 lot, Real order nahi. Margin {RUPEE}{used / 1e5:.2f} / {caps['margin'] / 1e5:.0f} lakh.", SMALL),
                                   Spacer(1, 4), t, Spacer(1, 10)]))

    story += [Paragraph("Note", H2), Paragraph(
        f"Close, BUY point aur weekly RSI {as_of} ke daily close se hain (algo ka hi Top Bottom engine, Sahi data). Aaj ka live price shaamil nahi. "
        "Stock ke naam par click karein: chart khulega. Sirf signals aur paper trading hai, Real order nahi. Yeh investment advice nahi hai.", SMALL)]

    def footer(c, d):
        c.setFont(UI, 7.5)
        c.setFillColor(MUTED)
        c.drawString(15 * mm, 10 * mm, "Algo app · Top Bottom best stocks")
        c.drawRightString(195 * mm, 10 * mm, f"Page {d.page}")

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=14 * mm, bottomMargin=16 * mm,
                      title="Top Bottom Best Stocks", author="Algo app").build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
