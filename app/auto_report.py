"""The ONE Auto Stocks PDF (owner, 8 Dec 2026: 'pdf direct connect ... roj ussi link me update hua kare', 'bus ek hi pdf rahe').
GET /api/auto-picks/report.pdf builds it fresh from the latest scan every time: how stocks are chosen, then today's sectors, Best stocks, picks and
the running Auto stocks. Read only."""
from __future__ import annotations

import datetime as dt
import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

_ss = getSampleStyleSheet()
P = ParagraphStyle("p", parent=_ss["Normal"], fontSize=9.5, leading=13.5)
SMALL = ParagraphStyle("sm", parent=P, fontSize=8.3, leading=10.5)
B = ParagraphStyle("b", parent=P, leftIndent=12, bulletIndent=2)
W = 170 * mm
PAL = [("#1e40af", "#eff4ff"), ("#7c3aed", "#f5f0ff"), ("#0e7490", "#ecfbfd"), ("#c2410c", "#fff4ec"),
       ("#b91c1c", "#fff0f0"), ("#047857", "#ebfbf3"), ("#a16207", "#fffbea")]
CHIPS = [("Strong sector", "#1e40af"), ("Steady leader", "#7c3aed"), ("F&amp;O", "#0e7490"), ("Nifty se aage", "#c2410c"),
         ("Backtest pass", "#b91c1c"), ("Only BUY", "#047857")]
NAMES = {"psu_bank": "PSU Bank", "bank": "Banking", "fin_service": "Financial Services", "pvt_bank": "Private Bank", "pharma": "Pharma",
         "it": "IT", "auto": "Auto", "fmcg": "FMCG", "metal": "Metal", "energy": "Energy", "realty": "Realty", "media": "Media",
         "infra": "Infrastructure", "pse": "PSE", "cpse": "CPSE", "capital_markets": "Capital Market", "chemicals": "Chemicals",
         "consumer_durables": "Consumer Durables", "defence": "Defence", "oil_gas": "Oil & Gas", "healthcare": "Healthcare"}


def _esc(x) -> str:
    return str(x).replace("₹", "Rs ").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _bl(items):
    return [Paragraph(t, B, bulletText="•") for t in items]


def _section(text, color):
    t = Table([[Paragraph(f"<b>{text}</b>", ParagraphStyle("s", parent=P, fontSize=12, textColor=colors.white))]], colWidths=[W])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(color)), ("LEFTPADDING", (0, 0), (-1, -1), 8),
                           ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    return [Spacer(1, 8), t, Spacer(1, 5)]


def _step(n, tag, title, body):
    dark, light = PAL[(n - 1) % len(PAL)]
    left = [Paragraph(f"<b>{n}</b>", ParagraphStyle("n", parent=P, fontSize=18, leading=20, alignment=1, textColor=colors.white)),
            Paragraph(tag, ParagraphStyle("i", parent=P, fontSize=6.5, alignment=1, textColor=colors.white))]
    head = Paragraph(f"<b>{title}</b>", ParagraphStyle("t", parent=P, fontSize=11, textColor=colors.HexColor(dark), spaceAfter=2))
    t = Table([[left, [head] + _bl(body)]], colWidths=[18 * mm, W - 18 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, 0), colors.HexColor(dark)), ("BACKGROUND", (1, 0), (1, 0), colors.HexColor(light)),
                           ("VALIGN", (0, 0), (0, 0), "MIDDLE"), ("VALIGN", (1, 0), (1, 0), "TOP"),
                           ("LINEBELOW", (0, 0), (-1, -1), 2, colors.HexColor(dark)), ("LEFTPADDING", (1, 0), (1, 0), 10),
                           ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    return KeepTogether([t, Spacer(1, 5)])


def _table(rows, widths, head_color, row_colors=None):
    hdr = [Paragraph(f"<font color='white'><b>{c}</b></font>", SMALL) for c in rows[0]]
    body = [[c if not isinstance(c, str) else Paragraph(c, SMALL) for c in r] for r in rows[1:]]
    t = Table([hdr] + body, colWidths=widths, repeatRows=1)
    style = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(head_color)), ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d6d9e0")),
             ("VALIGN", (0, 0), (-1, -1), "TOP")]
    for i, c in enumerate(row_colors or [], start=1):
        if c:
            style.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor(c)))
    t.setStyle(TableStyle(style))
    return t


CHART = "https://www.tradingview.com/chart/?symbol=NSE:{}"


def _chart(sym: str, bold: bool = True) -> str:
    """The stock's name as a link to its daily chart (owner, 8 Dec 2026: 'pdf se stock ke chart bhi open hojaye')."""
    t = f"<b>{_esc(sym)}</b>" if bold else _esc(sym)
    return f"<link href='{CHART.format(_esc(sym).replace('&amp;', '_'))}' color='#1d4ed8'><u>{t}</u></link>"


def _f(v, suf=""):
    return "–" if v is None else f"{v}{suf}"


def build(st: dict, items: list[dict], caps: dict) -> bytes:
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).strftime("%d %b %Y, %H:%M")
    rot = {x["key"]: x for x in (st.get("rotation") or {}).get("sectors", [])}
    strong = st.get("strong") or []
    s = []
    ban = Table([[Paragraph("Auto Stocks: stock kaise aate hain", ParagraphStyle("bt", parent=_ss["Title"], fontSize=20, textColor=colors.white, spaceAfter=2))],
                 [Paragraph(f"Algo app  ·  Top-Bottom  ·  sirf BUY  ·  Paper  ·  report {now} IST  ·  data {st.get('rotation_as_of') or (st.get('rotation') or {}).get('as_of') or '–'}",
                            ParagraphStyle("bs", parent=P, fontSize=9, alignment=1, textColor=colors.HexColor("#dbe7ff")))]], colWidths=[W])
    ban.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#0f2a5c")), ("TOPPADDING", (0, 0), (-1, -1), 9),
                             ("BOTTOMPADDING", (0, 1), (-1, 1), 11), ("LINEBELOW", (0, 1), (-1, 1), 4, colors.HexColor("#f59e0b"))]))
    s += [ban, Spacer(1, 6)]

    # ---- today (live) ---------------------------------------------------------------------------------------------------------
    s += _section("Aaj ka haal", "#047857")
    used = sum(i.get("margin") or 0 for i in items)
    kpi = [("Status", "ON" if st.get("enabled", True) else "OFF"), ("Last scan", (st.get("ran_at") or "abhi nahi").replace("T", " ")),
           ("Leading sector", NAMES.get(st.get("leading"), st.get("leading") or "–")), ("Picks", str(len(st.get("picks") or []))),
           ("Auto stocks", str(len(items))), ("Margin (est.)", f"Rs {used / 1e5:.1f} / {caps['margin'] / 1e5:.0f} lakh")]
    k = Table([[Paragraph(f"<font size=7 color='#555555'>{a}</font><br/><b>{_esc(b)}</b>", ParagraphStyle("k", parent=P, alignment=1)) for a, b in kpi]],
              colWidths=[W / 6] * 6)
    k.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#ecfdf5")), ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#047857")),
                           ("LINEAFTER", (0, 0), (-2, 0), 0.5, colors.HexColor("#a7f3d0")), ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    s += [k, Spacer(1, 6)]

    sec = st.get("sectors") or []
    if sec:
        vc = {"STRONG": "#047857", "WEAK": "#b91c1c", "MIXED": "#6b7280", "N/A": "#9ca3af"}
        cells = [Paragraph(f"<font color='white'><b>{_esc(x['index'])}</b><br/>{x['verdict']}</font>", ParagraphStyle("v", parent=SMALL, alignment=1)) for x in sec]
        per = 5
        grid = [cells[i:i + per] + [""] * (per - len(cells[i:i + per])) for i in range(0, len(cells), per)]
        g = Table(grid, colWidths=[W / per] * per)
        style = [("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4), ("GRID", (0, 0), (-1, -1), 2, colors.white)]
        for n, x in enumerate(sec):
            style.append(("BACKGROUND", (n % per, n // per), (n % per, n // per), colors.HexColor(vc.get(x["verdict"], "#9ca3af"))))
        g.setStyle(TableStyle(style))
        s += [Paragraph("<b>Sectors</b> (index RSI daily / weekly / monthly: teeno 60+ = STRONG)", P), Spacer(1, 3), g, Spacer(1, 6)]

    rows = [["Strong sector", "3 mahine", "Top 5 steady leaders"]]
    for key in strong:
        x = rot.get(key)
        if x is None:
            continue
        lead = " (leading)" if key == st.get("leading") else ""
        rows.append([f"<b>{NAMES.get(key, key)}</b>{lead}", _f((x.get('now') or {}).get('m3'), '%'),
                     ", ".join(f"{_chart(c['symbol'], False)} ({c.get('hits')}/{c.get('years')})" for c in x.get("consistent", [])[:5]) or "–"])
    if len(rows) > 1:
        s += [_table(rows, [40 * mm, 20 * mm, W - 60 * mm], "#7c3aed", ["#f5f0ff" if i % 2 else None for i in range(len(rows) - 1)]), Spacer(1, 6)]

    picks = st.get("picks") or []
    rows = [["Stock", "Sector", "Close", "BUY point", "Wkly RSI", "vs Nifty 3m / 6m", "Backtest (closes)"]]
    for p in picks:
        bt, rs = p.get("bt") or {}, p.get("rs") or {}
        rows.append([_chart(p["symbol"]), ", ".join(NAMES.get(k, k) for k in p.get("sectors", [])), _f(p.get("close")),
                     _f(p.get("point")) if p.get("point") is not None else "signal aa chuka", _f(round(p["weekly_rsi"], 1) if p.get("weekly_rsi") else None),
                     f"{_f(rs.get('vs_nifty_3m'), '%')} / {_f(rs.get('vs_nifty_6m'), '%')}",
                     f"{bt.get('trades')} trades · PF {bt.get('pf')} · DD {bt.get('max_dd_pct')}%"])
    s += [Paragraph(f"<b>Aaj ke picks ({len(picks)})</b>", P), Spacer(1, 3)]
    s += [_table(rows, [28 * mm, 22 * mm, 17 * mm, 20 * mm, 14 * mm, 26 * mm, W - 127 * mm], "#b91c1c", ["#dcfce7"] * len(picks))
          if picks else Paragraph("Aaj koi stock har shart par khara nahi utra. Ye aam baat hai: kamzor stock lene se khaali rehna behtar hai.", P), Spacer(1, 6)]

    rows = [["Auto stock", "Contract", "Lot", "LTP", "Paper position", "Margin (est.)"]]
    for i in items:
        pos = i.get("position") or {}
        rows.append([_chart(i["symbol"]), _esc(i.get("contract") or ""), f"{i.get('lots')} × {i.get('lot_size')}", _f(i.get("ltp")),
                     f"<font color='#047857'><b>BUY @ {pos.get('entry_price')}</b></font>" if pos else "agle BUY ka intezaar",
                     f"Rs {(i.get('margin') or 0) / 1e5:.2f} lakh"])
    s += [Paragraph(f"<b>Chal rahe Auto stocks ({len(items)})</b>", P), Spacer(1, 3)]
    s += [_table(rows, [26 * mm, 40 * mm, 20 * mm, 20 * mm, 38 * mm, W - 144 * mm], "#0e7490") if items else Paragraph("Abhi koi nahi.", P), Spacer(1, 4)]

    log = [l for l in st.get("log") or [] if any(w in l.get("msg", "") for w in (" added", " removed", " replaced", "scan done", "skipped", "failed"))][:8]
    if log:
        s += [Paragraph("<b>Haal ke badlav</b>", P)] + [Paragraph(f"<font color='#6b7280'>{_esc(l['at'])}</font>  {_esc(l['msg'])}", SMALL, bulletText="•") for l in log]

    # ---- how it works --------------------------------------------------------------------------------------------------------
    s += [PageBreak()]
    s += _section("Stock kaise chune jaate hain", "#1e40af")
    ch = Table([[Paragraph(f"<b>{t}</b>", ParagraphStyle("ch", parent=SMALL, alignment=1, textColor=colors.white)) for t, _ in CHIPS]], colWidths=[W / 6] * 6)
    ch.setStyle(TableStyle([("BACKGROUND", (i, 0), (i, 0), colors.HexColor(c)) for i, (_, c) in enumerate(CHIPS)] +
                           [("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("LINEAFTER", (0, 0), (-2, 0), 2, colors.white)]))
    s += [ch, Spacer(1, 6)]
    s.append(_step(1, "SECTOR", "Sector ki taakat", ["18 sectors ke index ka RSI(14): daily, weekly, monthly.",
                                                    "<b>STRONG</b> = teeno 60 se upar. Aage sirf STRONG sectors ke stock dekhe jaate hain."]))
    s.append(_step(2, "LEADERS", "Leading sector aur steady leaders", [
        "Pichhle 3 mahine ki kamai se sector ki ranking; sabse upar = leading sector.",
        "Jin saalon mein sector market se aage raha, unme jo stock apne sector se baar-baar aage raha, wo <b>steady leader</b> (2017 se).",
        "Roz ka kaarobaar kam se kam Rs 2 crore. Har strong sector ke <b>top 5</b>, strongest sector pehle."]))
    s.append(_step(3, "F&amp;O", "Sirf F&amp;O stock", ["Jinka future nahi chalta wo apne aap hat jaate hain; jodte waqt chalu contract na mile to bhi."]))
    s.append(_step(4, "TAAKAT", "Stock ki apni taakat", [f"<b>Weekly RSI {caps['rsi']:.0f} se upar.</b>",
                                                         "<b>Nifty se aage:</b> 3 aur 6 mahine dono mein Nifty 50 se zyada kamai, aur badhat badh rahi ho."]))
    s.append(_step(5, "BACKTEST", "Apna backtest (Only BUY, ~4 saal)", [
        "Wahi Top-Bottom engine, sirf BUY trades, har trade <b>din ke close</b> ke daam par.",
        "Pass: 4+ trades, kul kamai plus, profit factor 1.3+, sabse buri girawat 25% ya kam."]))
    s.append(_step(6, "PAPER", "Paper mein jodna", [
        "1 lot stock future, <b>Only BUY</b>, sirf Paper; Real order system ko khabar nahi jaati.",
        "Signal aaye ya na aaye, stock jud jaata hai; BUY tab jab din ka close BUY point ke upar jaaye (saare Top-Bottom rules lagte hain).",
        f"Kul margin Rs {caps['margin'] / 1e5:.0f} lakh tak, har stock ka risk Rs {caps['risk'] / 1e5:.0f} lakh tak."]))
    s.append(_step(7, "ROZ", "Roz ki dekh-bhaal", [
        f"Har trading din {caps['run_after']} IST ke baad apne aap.",
        "Jab tak Rs 20 lakh ka margin poora nahi lagta, purana stock nahi hat'ta; naya Best stock bas saath mein jud jaata hai.",
        "Margin bhara ho to naya Best stock us stock ki jagah leta hai jisme BUY nahi aaya, jo kam se kam 10 trading din purana hai aur rank mein neeche hai.",
        "Khula BUY kabhi nahi hat'ta; apne stop tak chalta hai.",
        "Lagatar 3 BUY stop loss par ghaate mein: stock bahar, 60 din tak wapas nahi."]))
    s += _section("Dhyan rakhne wali baatein", "#c2410c") + _bl([
        "Sab kuch abhi <b>sirf Paper</b> hai. Real tabhi jab aap kahenge.",
        "Kai din koi stock nahi aayega. Ye galti nahi.",
        "Ye pichhle data par bana system hai; aage ki kamai ki guarantee nahi."])

    s.insert(1, Paragraph("<font color='#6b7280'>Stock ke naam par click karein: uska daily chart khulega (TradingView).</font>",
                          ParagraphStyle("hint", parent=SMALL, alignment=1, spaceBefore=3)))

    def frame(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#d1d5db"))
        canvas.setLineWidth(0.5)
        canvas.line(20 * mm, 12 * mm, A4[0] - 20 * mm, 12 * mm)
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#6b7280"))
        canvas.drawString(20 * mm, 8 * mm, f"Auto Stocks report  ·  {now} IST  ·  Paper only, not investment advice")
        canvas.drawRightString(A4[0] - 20 * mm, 8 * mm, f"Page {doc.page}")
        canvas.restoreState()

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=14 * mm, bottomMargin=18 * mm,
                      title="Auto Stocks report", author="Algo app").build(s, onFirstPage=frame, onLaterPages=frame)
    return buf.getvalue()
