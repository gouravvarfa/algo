"""Build app/providers/sector_members.json (sector key -> member symbols) for Auto stocks from the scanner's two files, exactly like the scanner
(sector_strength_service.load_constituents + eod/sectors.add_industry_members). Run again when the scanner's lists change.
Usage: python scripts/build_sector_members.py <sector_constituents.json> <nse_industry.csv>"""
import csv
import json
import sys
from pathlib import Path

INDUSTRY_TO_SECTORS = {"Healthcare": ["pharma", "healthcare"], "Information Technology": ["it"], "Automobile and Auto Components": ["auto"],
                       "Fast Moving Consumer Goods": ["fmcg"], "Metals & Mining": ["metal"], "Oil Gas & Consumable Fuels": ["oil_gas", "energy"],
                       "Power": ["energy"], "Realty": ["realty"], "Media Entertainment & Publication": ["media"], "Chemicals": ["chemicals"],
                       "Consumer Durables": ["consumer_durables"], "Construction": ["infra"], "Construction Materials": ["infra"], "Capital Goods": ["infra"]}
PSU_BANKS = {"SBIN", "PNB", "BANKBARODA", "CANBK", "UNIONBANK", "BANKINDIA", "INDIANB", "IOB", "UCOBANK", "CENTRALBK", "MAHABANK", "PSB"}


def build(constituents: dict, industry_rows: list[dict]) -> dict:
    m: dict[str, set] = {}
    for key, rows in constituents["sectors"].items():
        for r in rows:
            m.setdefault(key, set()).add(r["symbol"].strip().upper())
    for r in industry_rows:
        sym, ind, name = r["symbol"].strip().upper(), (r.get("industry") or "").strip(), (r.get("company") or "").lower()
        keys = list(INDUSTRY_TO_SECTORS.get(ind, []))
        if ind == "Financial Services":
            keys.append("fin_service")
            if " bank" in name and "finance" not in name:
                keys += ["bank", "psu_bank" if sym in PSU_BANKS else "pvt_bank"]
        for k in keys:
            m.setdefault(k, set()).add(sym)
    return {k: sorted(v) for k, v in sorted(m.items())}


if __name__ == "__main__":
    cons = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    with open(sys.argv[2], encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    out = Path(__file__).resolve().parent.parent / "app" / "providers" / "sector_members.json"
    data = build(cons, rows)
    out.write_text(json.dumps({"source": f"scanner sector_constituents.json ({cons.get('snapshot_date', '')}) + nse_industry.csv", "sectors": data}, indent=0), encoding="utf-8")
    print(out, {k: len(v) for k, v in data.items()})
