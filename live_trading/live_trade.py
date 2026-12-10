"""Upbit auto-trading of a frozen trend portfolio.

config.json "portfolio": "BTC" (default since 2026-12-10, paper_trading/portfolio_btc_frozen.py)
or "MULTI" (the V6 10-coin portfolio, paper_trading/portfolio_frozen.py).

Default is DRY RUN: computes and prints the orders, places nothing.
Real orders only with --live.

  python live_trade.py                 # dry run (virtual 300,000 KRW if no keys)
  python live_trade.py --live          # real orders
  python live_trade.py --live --adopt  # first live run: hand the coins already in the account to the bot
  python live_trade.py --live --force  # re-run today's decision

Signals: Binance USDT 1h data (the data the strategy was validated on).
Execution: Upbit KRW market orders. Coins not listed on Upbit KRW stay in cash.

The bot keeps its own ledger (cash + coin volumes it owns) in the state file.
It only values and trades what is in that ledger, so other KRW or coins in the
same account are never sold and never hide a loss from the kill switch.
"""

import argparse
import csv
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "paper_trading"))
import portfolio_btc_frozen  # noqa: E402
import portfolio_frozen  # noqa: E402
import strategy_frozen as S  # noqa: E402
from paper_trade_multi import fetch_recent  # noqa: E402
from upbit_client import UpbitClient, DryRunClient  # noqa: E402
from state_lock import file_lock  # noqa: E402
import notify  # noqa: E402

CONFIG = ROOT / "config.json"
KEYS = ROOT / "upbit_keys.env"
STATE = ROOT / "live_state.json"
DRY_STATE = ROOT / "dry_state.json"
LOG = ROOT / "live_log.csv"

PORTFOLIOS = {"BTC": portfolio_btc_frozen, "MULTI": portfolio_frozen}
P = portfolio_btc_frozen  # set from config.json in run()

DEFAULT_CONFIG = {
    "portfolio": "BTC",           # "BTC" (BTC_TREND) or "MULTI" (V6 10 coins)
    "capital_cap_krw": 300_000,   # the bot never manages more than this
    "kill_drawdown": 0.50,        # halt if managed value falls 50% below its peak (BTC_TREND backtest MDD -43%)
    "rebalance_tolerance": 0.10,  # act on a coin only if off target by >= 10% of one slot
    "min_order_krw": 5_000,       # Upbit minimum order
    "fee_buffer": 0.002,          # keep 0.2% of KRW aside for fees
    "upbit_fee": 0.0005,          # Upbit KRW market fee, used by the dry-run simulation
    "order_pause_sec": 0.25,      # pause between real orders (Upbit rate limits)
}
LOG_COLUMNS = ["time_utc", "decision_time_utc", "mode", "market", "side", "krw", "volume",
               "price", "target_weight", "result"]


_REPORT = []  # this run's lines, sent to Telegram at the end (if switched on)


def log(msg):
    print(f"[LIVE] {msg}", flush=True)
    _REPORT.append(str(msg))


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG.exists():
        cfg.update(json.loads(CONFIG.read_text(encoding="utf-8")))
    return cfg


def load_keys():
    ak, sk = os.environ.get("UPBIT_ACCESS_KEY"), os.environ.get("UPBIT_SECRET_KEY")
    if KEYS.exists():
        for line in KEYS.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                if k.strip() == "UPBIT_ACCESS_KEY":
                    ak = v.strip()
                elif k.strip() == "UPBIT_SECRET_KEY":
                    sk = v.strip()
    return ak, sk


def use_portfolio(cfg):
    global P
    name = str(cfg.get("portfolio", "BTC")).upper()
    if name not in PORTFOLIOS:
        sys.exit(f"config.json portfolio must be one of {sorted(PORTFOLIOS)}, got {name!r}")
    P = PORTFOLIOS[name]
    return name


def fetch_all():
    closes = {}
    for sym in P.UNIVERSE:
        try:
            closes[sym] = fetch_recent(sym)
        except Exception as e:  # check_data() then blocks the day's orders
            print(f"WARNING: {sym} fetch failed ({e})")
    return pd.DataFrame(closes)


def frozen_hash():
    h = hashlib.sha256()
    for f in [S.__file__, P.__file__]:
        h.update(Path(f).read_bytes())
    return h.hexdigest()[:12]


def market_of(symbol):
    return "KRW-" + symbol.replace("USDT", "")


def currency_of(symbol):
    return symbol.replace("USDT", "")


def new_state():
    return {"units": {}, "last_decision": None, "peak": 0.0, "halted": False,
            "frozen_hash": frozen_hash(), "cash": None, "holdings": {}, "portfolio": None}


def init_ledger(state, balances, prices, cfg, adopt):
    """First run: decide what the bot owns. Without --adopt it owns no coins."""
    holdings, adopted = {}, 0.0
    if adopt:
        for s in P.UNIVERSE:
            c, m = currency_of(s), market_of(s)
            if m in prices and balances.get(c, 0.0) > 0:
                holdings[c] = balances[c]
                adopted += balances[c] * prices[m]
    state["holdings"] = holdings
    state["cash"] = min(balances.get("KRW", 0.0), max(0.0, cfg["capital_cap_krw"] - adopted))
    return adopted


def bot_balances(state, balances):
    """The bot's share of the account: its ledger, clamped to what is really there."""
    out = {"KRW": min(state["cash"], balances.get("KRW", 0.0))}
    for c, v in state["holdings"].items():
        out[c] = min(v, balances.get(c, 0.0))
    return out


def check_data(panel, d):
    """Every coin must have fresh data. A missing coin would otherwise be sold."""
    bad = []
    for s in P.UNIVERSE:
        if s not in panel or panel[s].last_valid_index() is None or panel[s].last_valid_index() < d:
            bad.append(s)
    return bad


def simulate_fills(state, orders, fee):
    """Dry run: apply the planned orders to the ledger as if filled at the planned price."""
    for o in orders:
        c = o["market"].replace("KRW-", "")
        if o["side"] == "ask":
            vol = min(o["volume"], state["holdings"].get(c, 0.0))
            state["holdings"][c] = state["holdings"].get(c, 0.0) - vol
            state["cash"] += vol * o["price"] * (1 - fee)
        else:
            state["cash"] -= o["krw"] * (1 + fee)
            state["holdings"][c] = state["holdings"].get(c, 0.0) + o["krw"] / o["price"]


def apply_real_fills(state, before, after, orders):
    """Live: move the real balance changes of the traded coins into the ledger."""
    state["cash"] = max(0.0, state["cash"] + after.get("KRW", 0.0) - before.get("KRW", 0.0))
    for m in {o["market"] for o in orders}:
        c = m.replace("KRW-", "")
        state["holdings"][c] = max(0.0, state["holdings"].get(c, 0.0)
                                   + after.get(c, 0.0) - before.get(c, 0.0))


def latest_decision(panel):
    targets = pd.DataFrame({s: S.target_exposure(panel[s].dropna()) for s in panel}).reindex(panel.index)
    decisions = panel.index[panel.index.hour == S.DECISION_HOUR_UTC]
    d = decisions[-1]
    age_h = (panel.index[-1] - d) / pd.Timedelta("1h")
    return d, {s: float(targets.at[d, s]) for s in targets}, age_h


def plan_orders(weights, balances, prices, upbit_markets, cfg):
    """Pure function: returns (orders, summary). Sells come before buys."""
    tradable = {s: w for s, w in weights.items() if market_of(s) in upbit_markets}
    values = {s: balances.get(s.replace("USDT", ""), 0.0) * prices.get(market_of(s), 0.0)
              for s in P.UNIVERSE if market_of(s) in prices}
    krw = balances.get("KRW", 0.0)
    managed = krw + sum(values.values())
    capital = min(managed, cfg["capital_cap_krw"])
    slot = capital / len(P.UNIVERSE)
    tol = max(cfg["min_order_krw"], cfg["rebalance_tolerance"] * slot)

    sells, buys = [], []
    for s in P.UNIVERSE:
        m = market_of(s)
        if m not in prices:
            continue
        target = tradable.get(s, 0.0) * capital
        cur = values.get(s, 0.0)
        diff = target - cur
        vol_held = balances.get(s.replace("USDT", ""), 0.0)
        if target == 0 and cur >= cfg["min_order_krw"]:
            sells.append({"market": m, "side": "ask", "volume": vol_held, "krw": cur,
                          "price": prices[m], "target_weight": 0.0})
        elif diff <= -tol:
            vol = min(vol_held, -diff / prices[m])
            sells.append({"market": m, "side": "ask", "volume": vol, "krw": -diff,
                          "price": prices[m], "target_weight": tradable.get(s, 0.0)})
        elif diff >= tol:
            buys.append({"market": m, "side": "bid", "krw": diff, "volume": diff / prices[m],
                         "price": prices[m], "target_weight": tradable.get(s, 0.0)})

    # Buys are funded by current KRW plus what the sells release, never more.
    budget = krw + sum(o["krw"] for o in sells)
    budget = min(budget, capital) * (1 - cfg["fee_buffer"])
    want = sum(o["krw"] for o in buys)
    scale = min(1.0, budget / want) if want > 0 else 1.0
    final_buys = []
    for o in buys:
        o["krw"] = int(o["krw"] * scale)
        o["volume"] = o["krw"] / o["price"]
        if o["krw"] >= cfg["min_order_krw"]:
            final_buys.append(o)
    summary = {"krw": krw, "coin_value": sum(values.values()), "managed": managed,
               "capital": capital, "slot": slot, "tolerance": tol,
               "not_on_upbit": [s for s in P.UNIVERSE if market_of(s) not in upbit_markets]}
    return sells + final_buys, summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="place real orders")
    ap.add_argument("--force", action="store_true", help="act again on an already handled decision")
    ap.add_argument("--adopt", action="store_true",
                    help="first run only: the universe coins already in the account become the bot's")
    a = ap.parse_args()
    cfg = load_config()
    mode = "LIVE" if a.live else "DRY_RUN"
    state_file = STATE if a.live else DRY_STATE
    # guard.py edits the same ledger when it sells intraday; never write it at the same time.
    _REPORT.clear()
    title = f"BTC 매매 {'실전' if a.live else '드라이런'}"
    try:
        with file_lock(state_file):
            run(a, cfg, mode, state_file)
    except BaseException as e:
        if not isinstance(e, KeyboardInterrupt):
            detail = e.code if isinstance(e, SystemExit) else f"{type(e).__name__}: {e}"
            if detail not in (None, 0):
                notify.send(f"{title} 오류", "\n".join(_REPORT[-15:] + [f"오류: {detail}"]), log=print)
        raise
    notify.send(title, "\n".join(_REPORT), log=print)


def run(a, cfg, mode, state_file):
    pname = use_portfolio(cfg)
    ak, sk = load_keys()
    if a.live and not (ak and sk):
        sys.exit("--live needs UPBIT_ACCESS_KEY / UPBIT_SECRET_KEY in upbit_keys.env")
    real = UpbitClient(ak, sk) if (ak and sk) else None

    state = json.loads(state_file.read_text()) if state_file.exists() else new_state()
    state.setdefault("cash", None)
    state.setdefault("holdings", {})
    fresh = state["cash"] is None
    prev = state.get("portfolio") or (None if fresh else "MULTI")  # ledgers before 2026-12-10 were V6
    if prev and prev != pname:
        outside = [c for c, v in state["holdings"].items() if v > 0 and c + "USDT" not in P.UNIVERSE]
        if outside:
            sys.exit(f"{state_file.name} holds {outside} from the {prev} portfolio, which {pname} does not "
                     f"trade. Sell them in the Upbit app and delete {state_file.name} (or set "
                     f'"portfolio": "{prev}" in config.json).')
        log(f"portfolio changed {prev} -> {pname}: strategy state reset, ledger kept")
        state["units"] = {}
        state["frozen_hash"] = frozen_hash()
    state["portfolio"] = pname
    if a.adopt and not fresh:
        sys.exit(f"--adopt is only for the first run ({state_file.name} already has a ledger)")
    if a.live:
        client = real
    else:
        virtual = {"KRW": float(cfg["capital_cap_krw"])} if fresh else \
            {"KRW": state["cash"], **state["holdings"]}
        client = DryRunClient(real, virtual)
    log(f"mode={mode} portfolio={pname} cap={cfg['capital_cap_krw']:,} KRW "
        f"keys={'yes' if real else 'no'} state={state_file.name}")

    if state.get("frozen_hash") != frozen_hash():
        log("WARNING: frozen strategy files changed since this account started.")
    if state.get("halted"):
        log(f"HALTED by kill switch. Inspect, then delete 'halted' in {state_file.name} to resume.")
        return

    panel = fetch_all()
    d, targets, age_h = latest_decision(panel)
    if age_h > 6:
        log(f"Signal data is stale ({age_h:.0f}h after decision bar). No orders.")
        return
    bad = check_data(panel, d)
    if bad or any(np.isnan(targets.get(s, np.nan)) for s in P.UNIVERSE):
        log(f"Signal data missing or incomplete for {bad or 'some coins'}. No orders today.")
        return
    if state["last_decision"] == str(d) and not a.force:
        log(f"Decision {d} already handled. Nothing to do (use --force to re-run).")
        return

    markets = client.krw_markets()
    want_markets = [market_of(s) for s in P.UNIVERSE if market_of(s) in markets]
    prices = client.prices(want_markets)
    balances = client.balances()

    if fresh:
        adopted = init_ledger(state, balances, prices, cfg, a.adopt)
        if a.adopt and a.live and DRY_STATE.exists():
            state["units"] = json.loads(DRY_STATE.read_text()).get("units", {})
            log("units taken over from dry_state.json")
        log(f"new ledger: cash {state['cash']:,.0f} KRW, adopted coins {adopted:,.0f} KRW")
    ignored = [c for c in (currency_of(s) for s in P.UNIVERSE)
               if balances.get(c, 0.0) > state["holdings"].get(c, 0.0) + 1e-12
               and market_of(c + "USDT") in prices
               and (balances[c] - state["holdings"].get(c, 0.0)) * prices[market_of(c + "USDT")] >= 1]
    if ignored:
        log(f"not the bot's, left untouched: {ignored}")

    units, weights = P.decide(state["units"], targets)
    mine = bot_balances(state, balances)
    orders, summ = plan_orders(weights, mine, prices, markets, cfg)

    log(f"decision {d} | bot equity {summ['managed']:,.0f} KRW | capital {summ['capital']:,.0f} "
        f"| slot {summ['slot']:,.0f} | tolerance {summ['tolerance']:,.0f}")
    if summ["not_on_upbit"]:
        log(f"not on Upbit KRW (kept as cash): {summ['not_on_upbit']}")
    for s in P.UNIVERSE:
        flag = "" if market_of(s) in markets else "  (cash)"
        log(f"  {s:9s} target {weights[s]:6.1%}{flag}")

    # Kill switch on the bot's own equity (its ledger), not capped and not the whole account.
    state["peak"] = max(state.get("peak", 0.0), summ["managed"])
    if state["peak"] > 0 and summ["managed"] < state["peak"] * (1 - cfg["kill_drawdown"]):
        state["halted"] = True
        state_file.write_text(json.dumps(state, indent=2))
        log(f"KILL SWITCH: bot equity {summ['managed']:,.0f} < {1 - cfg['kill_drawdown']:.0%} of peak "
            f"{state['peak']:,.0f}. No orders. Trading halted.")
        return

    if not orders:
        log("No orders needed.")
    errors = 0
    new_log = not LOG.exists()
    with LOG.open("a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=LOG_COLUMNS)
        if new_log:
            w.writeheader()
        for i, o in enumerate(orders):
            if a.live and i:
                time.sleep(cfg["order_pause_sec"])
            try:
                if o["side"] == "ask":
                    res = client.sell_market(o["market"], o["volume"])
                else:
                    res = client.buy_market_krw(o["market"], o["krw"])
                result = "dry_run" if res.get("dry_run") else f"ok uuid={res.get('uuid')}"
            except Exception as e:  # keep going; one failed order must not block the rest
                result = f"ERROR {e}"
                errors += 1
            log(f"  {o['side']:3s} {o['market']:10s} {o['krw']:>10,.0f} KRW  -> {result}")
            w.writerow({"time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "decision_time_utc": str(d), "mode": mode, "market": o["market"],
                        "side": o["side"], "krw": round(o["krw"]), "volume": f"{o['volume']:.8f}",
                        "price": o["price"], "target_weight": round(o["target_weight"], 4),
                        "result": result})

    if a.live:
        if orders:
            time.sleep(1.0)  # let market orders settle before reading the balances again
            apply_real_fills(state, balances, client.balances(), orders)
    else:
        simulate_fills(state, orders, cfg["upbit_fee"])
    state["units"] = units
    state["frozen_hash"] = frozen_hash()
    # Reference prices for guard.py: intraday moves are measured from this run's prices.
    state["ref_prices"] = prices
    state["ref_time"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if errors:
        log(f"{errors} order(s) failed. Decision not marked done; run again to retry.")
    else:
        state["last_decision"] = str(d)
    state_file.write_text(json.dumps(state, indent=2))
    log(f"ledger: cash {state['cash']:,.0f} KRW, coins "
        + ", ".join(f"{c} {v:.8f}" for c, v in state["holdings"].items() if v > 0))
    log("done")


if __name__ == "__main__":
    main()
