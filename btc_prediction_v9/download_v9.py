"""Download V9 macro / flow data into data/.

  python download_v9.py

FRED (DTWEXBGS, DGS2), DefiLlama total stablecoin supply, Coinbase BTC-USD daily candles,
Binance BTCUSDT perpetual funding rates (data.binance.vision). V8 data must exist for prices.
"""

import io
import time
import zipfile
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
s = requests.Session()


def get(url, params=None, tries=5):
    for k in range(tries):
        try:
            r = s.get(url, params=params, timeout=60)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r
        except requests.RequestException:
            if k == tries - 1:
                raise
            time.sleep(2 ** k)


def fred(series_id):
    r = get("https://fred.stlouisfed.org/graph/fredgraph.csv", {"id": series_id})
    d = pd.read_csv(io.StringIO(r.text))
    d.columns = ["date", "value"]
    d["value"] = pd.to_numeric(d["value"], errors="coerce")
    d.dropna().to_csv(DATA / f"fred_{series_id}.csv", index=False)
    print(f"FRED {series_id}: {len(d)} rows, {d.date.iloc[0]} -> {d.date.iloc[-1]}")


def stablecoins():
    rows = get("https://stablecoins.llama.fi/stablecoincharts/all").json()
    d = pd.DataFrame({
        "date": pd.to_datetime([int(x["date"]) for x in rows], unit="s"),
        "total_usd": [sum((x.get("totalCirculatingUSD") or {}).values()) for x in rows],
    })
    d.to_csv(DATA / "stablecoins_total.csv", index=False, date_format="%Y-%m-%d")
    print(f"stablecoins: {len(d)} rows, {d.date.iloc[0].date()} -> {d.date.iloc[-1].date()}")


def coinbase_daily(start="2017-06-01", end="2026-12-01"):
    out, t = [], pd.Timestamp(start)
    end = pd.Timestamp(end)
    while t < end:
        t2 = min(t + pd.Timedelta(days=299), end)
        r = get("https://api.exchange.coinbase.com/products/BTC-USD/candles",
                {"granularity": 86400, "start": t.isoformat() + "Z", "end": t2.isoformat() + "Z"})
        out += r.json()
        t = t2
        time.sleep(0.4)
    d = pd.DataFrame(out, columns=["time", "low", "high", "open", "close", "volume"])
    d["date"] = pd.to_datetime(d["time"], unit="s")
    d = d.drop_duplicates("date").sort_values("date")[["date", "open", "high", "low", "close", "volume"]]
    d = d[d.date < end]
    d.to_csv(DATA / "coinbase_btcusd_1d.csv", index=False, date_format="%Y-%m-%d")
    print(f"coinbase: {len(d)} rows, {d.date.iloc[0].date()} -> {d.date.iloc[-1].date()}")


def funding(symbol="BTCUSDT", start="2019-09", end="2026-11"):
    parts = []
    for m in pd.period_range(start, end, freq="M"):
        url = (f"https://data.binance.vision/data/futures/um/monthly/fundingRate/{symbol}/"
               f"{symbol}-fundingRate-{m}.zip")
        r = get(url)
        if r is None:
            continue
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            raw = z.read(z.namelist()[0]).decode()
        first = raw.split("\n", 1)[0]
        d = pd.read_csv(io.StringIO(raw), header=0 if not first[:1].isdigit() else None)
        d = d.iloc[:, :3]
        d.columns = ["calc_time", "interval_h", "rate"]
        parts.append(d)
    d = pd.concat(parts)
    t = d["calc_time"].astype("int64")
    d["time"] = pd.to_datetime(t, unit="us" if t.max() > 10**14 else "ms")
    d = d.drop_duplicates("time").sort_values("time")[["time", "rate"]]
    d.to_csv(DATA / "funding_btcusdt.csv", index=False, date_format="%Y-%m-%d %H:%M:%S")
    print(f"funding: {len(d)} rows, {d.time.iloc[0]} -> {d.time.iloc[-1]}")


def main():
    DATA.mkdir(exist_ok=True)
    fred("DTWEXBGS")
    fred("DGS2")
    stablecoins()
    coinbase_daily()
    funding()


if __name__ == "__main__":
    main()
