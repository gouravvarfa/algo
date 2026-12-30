"""Parsing of Angel One getMarketData FULL depth (pure helper), and that it feeds the slippage calculator."""
from app.options.slippage import fill_slippage
from app.providers.angelone_client import _depth_rows

SAMPLE = {
    "fetched": [
        {"symbolToken": "43149", "tradingSymbol": "NIFTY05JAN24550PE", "ltp": 13.65,
         "depth": {
             "buy": [{"price": 13.60, "quantity": 1500, "orders": 5}, {"price": 13.55, "quantity": 3000, "orders": 8}],
             "sell": [{"price": 13.70, "quantity": 1200, "orders": 4}, {"price": 13.75, "quantity": 2500, "orders": 6}],
         },
         "totBuyQuan": 50000, "totSellQuan": 48000},
    ],
    "unfetched": [],
}


def test_parse_depth_rows():
    out = _depth_rows(SAMPLE)
    r = out["43149"]
    assert r["ltp"] == 13.65
    assert r["bids"][0] == (13.60, 1500)       # best bid first
    assert r["asks"][0] == (13.70, 1200)       # best ask first
    assert r["tot_buy"] == 50000


def test_rows_are_sorted_best_first():
    data = {"fetched": [{"symbolToken": "1", "ltp": 10, "depth": {
        "buy": [{"price": 9.90, "quantity": 100}, {"price": 9.95, "quantity": 200}],      # given out of order
        "sell": [{"price": 10.10, "quantity": 100}, {"price": 10.05, "quantity": 200}],
    }}]}
    r = _depth_rows(data)["1"]
    assert r["bids"][0][0] == 9.95             # highest bid first
    assert r["asks"][0][0] == 10.05            # lowest ask first


def test_empty_and_malformed():
    assert _depth_rows(None) == {}
    assert _depth_rows({"fetched": []}) == {}
    r = _depth_rows({"fetched": [{"symbolToken": "x", "ltp": 5}]})   # no depth key
    assert r["x"]["bids"] == [] and r["x"]["asks"] == []


def test_depth_feeds_slippage():
    r = _depth_rows(SAMPLE)["43149"]
    # mid = (13.60 + 13.70)/2 = 13.65; sell 1500 fills at best bid 13.60 -> slip 0.05
    s = fill_slippage(r["bids"], r["asks"], 1500, "sell", ltp=r["ltp"])
    assert abs(s - 0.05) < 1e-4
