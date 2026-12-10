"""Download V8 data from Binance's public archive (data.binance.vision), delisted pairs included.

  python download_v8.py            # 1) daily candles of every USDT pair  2) hourly candles of top-10 members
  python download_v8.py --daily    # only step 1
  python download_v8.py --hourly   # only step 2 (needs step 1)

Files: data/daily/{SYMBOL}.csv, data/hourly/{SYMBOL}_1h.csv. Re-running skips finished symbols
unless --refresh. Works from a PC as well (api.binance.com is not needed).
"""

import argparse
import io
import re
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import requests

import universe as U

LIST_URL = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
FILE_URL = "https://data.binance.vision/"
PREFIX = "data/spot/monthly/klines/"
COLS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
        "quote_volume", "trades", "taker_base", "taker_quote", "ignore"]
KEEP = ["open_time", "open", "high", "low", "close", "volume", "quote_volume"]
END_MONTH = "2026-11"

session = requests.Session()


def get(url, params=None, tries=5):
    for k in range(tries):
        try:
            r = session.get(url, params=params, timeout=60)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r
        except requests.RequestException:
            if k == tries - 1:
                raise
            time.sleep(2 ** k)


def list_keys(prefix, delimiter=None):
    out, marker = [], ""
    while True:
        params = {"prefix": prefix, "marker": marker}
        if delimiter:
            params["delimiter"] = delimiter
        text = get(LIST_URL, params).text
        tag = "Prefix" if delimiter else "Key"
        found = re.findall(rf"<{tag}>([^<]+)</{tag}>", text)
        found = [f for f in found if f != prefix]
        out += found
        if "<IsTruncated>true</IsTruncated>" not in text:
            return out
        nxt = re.search(r"<NextMarker>([^<]+)</NextMarker>", text)
        marker = nxt.group(1) if nxt else found[-1]


def usdt_symbols():
    prefixes = list_keys(PREFIX, delimiter="/")
    syms = sorted({p[len(PREFIX):].strip("/") for p in prefixes})
    return [s for s in syms if s.endswith("USDT")]


def read_zip(content):
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        raw = z.read(z.namelist()[0]).decode()
    first = raw.split("\n", 1)[0]
    header = 0 if not first[:1].isdigit() else None
    d = pd.read_csv(io.StringIO(raw), header=header, names=None if header == 0 else COLS)
    d.columns = COLS[: len(d.columns)]
    t = d["open_time"].astype("int64")
    unit = "us" if t.max() > 10**14 else "ms"  # Binance switched spot files to microseconds in 2025
    d["open_time"] = pd.to_datetime(t, unit=unit)
    return d[KEEP]


def fetch_symbol(symbol, interval, out_path):
    keys = [k for k in list_keys(f"{PREFIX}{symbol}/{interval}/") if k.endswith(".zip")]
    keys = [k for k in keys if k[-11:-4] <= END_MONTH]
    parts = []
    for k in sorted(keys):
        r = get(FILE_URL + k)
        if r is not None:
            parts.append(read_zip(r.content))
    if not parts:
        return symbol, 0
    d = pd.concat(parts).drop_duplicates("open_time").sort_values("open_time")
    d.to_csv(out_path, index=False, date_format="%Y-%m-%d %H:%M:%S")
    return symbol, len(d)


def run(jobs, workers):
    done = 0
    with ThreadPoolExecutor(workers) as ex:
        futs = [ex.submit(fetch_symbol, *j) for j in jobs]
        for f in as_completed(futs):
            sym, n = f.result()
            done += 1
            if done % 25 == 0 or done == len(jobs):
                print(f"  {done}/{len(jobs)} (last {sym}: {n} rows)", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--daily", action="store_true")
    ap.add_argument("--hourly", action="store_true")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--workers", type=int, default=16)
    a = ap.parse_args()
    both = not (a.daily or a.hourly)

    if a.daily or both:
        U.DAILY_DIR.mkdir(parents=True, exist_ok=True)
        snap = U.ROOT / "data" / f"upbit_market_all_{time.strftime('%Y-%m-%d')}.json"
        snap.write_text(get("https://api.upbit.com/v1/market/all").text)
        syms = usdt_symbols()
        bases = {U.base_of(s) for s in syms}
        syms = [s for s in syms if U.is_candidate(s, bases)]
        jobs = [(s, "1d", U.DAILY_DIR / f"{s}.csv") for s in syms
                if a.refresh or not (U.DAILY_DIR / f"{s}.csv").exists()]
        print(f"[daily] {len(syms)} candidate USDT pairs, {len(jobs)} to download", flush=True)
        run(jobs, a.workers)

    if a.hourly or both:
        U.HOURLY_DIR.mkdir(parents=True, exist_ok=True)
        vol = U.load_daily_volume()
        members = U.monthly_members(vol)
        upbit = U.monthly_members(vol, allowed_bases=U.upbit_krw_bases())
        need = sorted({s for m in (members, upbit) for syms in m.values() for s in syms}
                      | {"BTCUSDT", "ETHUSDT", "BNBUSDT", "XRPUSDT", "ADAUSDT", "LTCUSDT",
                         "LINKUSDT", "TRXUSDT", "DOGEUSDT", "SOLUSDT"})  # + V6 universe
        jobs = [(s, "1h", U.HOURLY_DIR / f"{s}_1h.csv") for s in need
                if a.refresh or not (U.HOURLY_DIR / f"{s}_1h.csv").exists()]
        print(f"[hourly] {len(need)} symbols ever in the top {U.TOP_N} (+Upbit-only variant, +V6), {len(jobs)} to download",
              flush=True)
        run(jobs, a.workers)


if __name__ == "__main__":
    sys.exit(main())
