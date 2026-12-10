"""V8 point-in-time universe: each month, the top-N USDT pairs by trailing 30-day quote volume.

Pre-registered in README_v8.md. Only information available before each month start is used.
"""

import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
DAILY_DIR = ROOT / "data" / "daily"
HOURLY_DIR = ROOT / "data" / "hourly"

TOP_N = 10
RANK_DAYS = 30
MIN_TRADED_DAYS = 25
MIN_HISTORY_DAYS = 61  # longest lookback 1440h = 60 days, plus margin

# Stablecoins, fiat, gold tokens, wrapped duplicates of BTC/ETH.
EXCLUDE = {
    "USDC", "BUSD", "TUSD", "USDP", "PAX", "DAI", "FDUSD", "USDS", "USDSB", "SUSD", "UST", "USTC",
    "USDE", "PYUSD", "RLUSD", "USD1", "XUSD", "BFUSD", "EURI", "AEUR", "EUR", "GBP", "AUD", "TRY",
    "BRL", "RUB", "UAH", "NGN", "BIDR", "IDRT", "BVND", "ZAR", "ARS", "PLN", "RON", "JPY", "MXN",
    "COP", "CZK", "BKRW", "VAI", "FRAX", "LUSD", "GUSD", "USDD", "USDJ", "USDX", "EURC", "U",
    "PAXG", "XAUT", "WBTC", "WBETH", "BETH",
}
LEVERAGED_SUFFIX = re.compile(r"^(?P<base>[A-Z0-9]+?)(UP|DOWN|BULL|BEAR)$")


def base_of(symbol):
    return symbol[:-4] if symbol.endswith("USDT") else None


def is_candidate(symbol, all_bases):
    base = base_of(symbol)
    if not base or base in EXCLUDE:
        return False
    m = LEVERAGED_SUFFIX.match(base)
    if m and m.group("base") in all_bases:  # BTCUP, ETHDOWN, BNBBULL ... (not JUP)
        return False
    return True


def segment_starts(series, max_gap_days=3):
    """For each date with data: the first date of its contiguous run (gaps > max_gap_days split runs).

    A gap means a delisting or a ticker reused by a different coin (old LUNA -> new LUNA).
    """
    idx = series.dropna().index
    if len(idx) == 0:
        return pd.Series(dtype="datetime64[ns]")
    new_run = idx.to_series().diff() > pd.Timedelta(days=max_gap_days)
    run_id = new_run.cumsum()
    return idx.to_series().groupby(run_id.values).transform("min")


def load_daily_volume(daily_dir=DAILY_DIR):
    """DataFrame [day x symbol] of quote volume (USDT); NaN where the pair did not trade."""
    vols = {}
    for p in sorted(daily_dir.glob("*.csv")):
        d = pd.read_csv(p, usecols=["open_time", "quote_volume"], parse_dates=["open_time"])
        d = d.drop_duplicates("open_time").set_index("open_time")["quote_volume"].astype(float)
        vols[p.stem] = d.sort_index()
    return pd.DataFrame(vols).sort_index()


def upbit_krw_bases(path=None):
    """Bases listed on Upbit KRW today (snapshot saved by download_v8.py). Today's list = survivorship."""
    import json
    path = path or sorted((ROOT / "data").glob("upbit_market_all_*.json"))[-1]
    return {m["market"][4:] for m in json.loads(Path(path).read_text()) if m["market"].startswith("KRW-")}


def monthly_members(vol, start="2018-01-01", end=None, top_n=TOP_N, allowed_bases=None):
    """{month_start (Timestamp, UTC midnight): [symbols]} using only data before month_start."""
    all_bases = {base_of(s) for s in vol.columns if base_of(s)}
    cands = [s for s in vol.columns if is_candidate(s, all_bases)]
    if allowed_bases is not None:
        cands = [s for s in cands if base_of(s) in allowed_bases]
    vol = vol[cands]
    seg_start = {c: segment_starts(vol[c]) for c in vol.columns}
    end = end or vol.index[-1] + pd.Timedelta(days=1)
    months = pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq="MS")
    out = {}
    for t in months:
        win = vol[(vol.index >= t - pd.Timedelta(days=RANK_DAYS)) & (vol.index < t)]
        if win.empty:
            continue
        last_day = t - pd.Timedelta(days=1)
        if last_day not in vol.index:
            continue
        traded_yday = vol.loc[last_day] > 0
        enough_days = (win > 0).sum() >= MIN_TRADED_DAYS
        ok = [c for c in vol.columns if traded_yday[c] and enough_days[c]
              and seg_start[c].loc[last_day] <= t - pd.Timedelta(days=MIN_HISTORY_DAYS)]
        score = win.sum()[ok].sort_values(ascending=False)
        out[t] = list(score.index[:top_n])
    return out


def members_table(members):
    rows = [{"month": t.date(), "rank": i + 1, "symbol": s}
            for t, syms in members.items() for i, s in enumerate(syms)]
    return pd.DataFrame(rows)
