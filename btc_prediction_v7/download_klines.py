"""Download Binance spot klines (any interval) into data/{SYMBOL}_{INTERVAL}.csv.

  python download_klines.py                          # BTCUSDT 15m from 2019-01
  python download_klines.py --interval 5m --start 2022-01-01

Re-running resumes from the last saved bar. Run it on your own PC
(cloud environments often cannot reach Binance).
"""

import argparse
import time
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
COLS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
        "quote_volume", "trades", "taker_buy_base", "taker_buy_quote", "ignore"]
URLS = ["https://api.binance.com/api/v3/klines", "https://data-api.binance.vision/api/v3/klines"]


def get(params):
    for attempt in range(6):
        url = URLS[attempt % len(URLS)]
        try:
            r = requests.get(url, params=params, timeout=30)
            r.raise_for_status()
            return r.json()
        except requests.RequestException as e:
            print(f"  retry {attempt + 1}: {e}", flush=True)
            time.sleep(2 ** attempt)
    raise RuntimeError("download failed (check internet / VPN)")


def download(symbol, interval, start):
    DATA_DIR.mkdir(exist_ok=True)
    path = DATA_DIR / f"{symbol}_{interval}.csv"
    old = None
    cursor = int(pd.Timestamp(start, tz="UTC").timestamp() * 1000)
    if path.exists():
        old = pd.read_csv(path, parse_dates=["open_time"])
        cursor = int(old["open_time"].max().timestamp() * 1000) + 1
    end_ms = int(time.time() * 1000)
    rows = []
    while cursor < end_ms:
        batch = get({"symbol": symbol, "interval": interval, "startTime": cursor, "limit": 1000})
        if not batch:
            break
        rows.extend(batch)
        cursor = int(batch[-1][0]) + 1
        if len(rows) % 50000 < 1000:
            print(f"  {symbol} {interval}: {len(rows):,} new bars", flush=True)
        time.sleep(0.05)
    new = pd.DataFrame(rows, columns=COLS)
    new = new[new["close_time"].astype("int64") < end_ms]  # completed bars only
    new["open_time"] = pd.to_datetime(new["open_time"], unit="ms", utc=True)
    df = pd.concat([old, new]) if old is not None else new
    df = df.drop_duplicates("open_time").sort_values("open_time")
    df.to_csv(path, index=False)
    print(f"{symbol} {interval}: {len(df):,} bars {df['open_time'].min()} -> {df['open_time'].max()}")
    print(f"saved: {path}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--symbol", default="BTCUSDT")
    p.add_argument("--interval", default="15m")
    p.add_argument("--start", default="2019-01-01")
    a = p.parse_args()
    download(a.symbol, a.interval, a.start)
