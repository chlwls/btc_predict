"""Intraday price guard for the coins the daily bot holds.

After live_trade.py trades (daily, around 10:20 KST), this process keeps watching the
Upbit prices of the coins in the bot's ledger and reacts when a move crosses one
of the rules in guard_config.json: send an alert, or sell all or part of the coin.

Default is DRY RUN: it alerts and records the sell in dry_state.json only.
Real sells only with --live (and then it uses live_state.json, like live_trade.py).

  python guard.py                # dry run, watches dry_state.json
  python guard.py --live         # real sells, watches live_state.json
  python guard.py --once         # one check and exit (for testing)
  python guard.py --test-alert   # send a test alert and exit

Safety:
- only the bot's ledger (state "holdings") is watched or sold, never other coins
- each rule fires at most once per coin per daily run (window rules: once per window)
- the ledger is locked while selling, so the daily run and the guard never collide
- if the kill switch has halted the bot, the guard only alerts
"""

import argparse
import csv
import json
import os
import subprocess
import sys
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import live_trade as L  # noqa: E402
from state_lock import acquire_forever, file_lock  # noqa: E402
from upbit_client import UpbitClient  # noqa: E402

GUARD_CONFIG = ROOT / "guard_config.json"
ALERT_ENV = ROOT / "guard_alert.env"
GUARD_STATE = ROOT / "guard_state.json"
DRY_GUARD_STATE = ROOT / "dry_guard_state.json"
INSTANCE = ROOT / "guard"

RULE_TYPES = {"drop_from_ref", "rise_from_ref", "drop_from_peak", "drop_in_window", "rise_in_window"}
DEFAULT_GUARD_CONFIG = {
    "poll_sec": 5,
    "heartbeat_min": 30,
    "retry_sec": 60,
    "max_sell_retries": 3,
    "rules": [
        {"name": "stop_loss", "type": "drop_from_ref", "pct": 8, "action": "sell", "fraction": 1.0},
        {"name": "take_profit", "type": "rise_from_ref", "pct": 15, "action": "sell", "fraction": 0.5,
         "enabled": False},
        {"name": "flash_crash", "type": "drop_in_window", "pct": 5, "window_min": 15, "action": "alert"},
        {"name": "flash_pump", "type": "rise_in_window", "pct": 7, "window_min": 15, "action": "alert",
         "enabled": False},
        {"name": "trailing_stop", "type": "drop_from_peak", "pct": 6, "arm_pct": 8,
         "action": "sell", "fraction": 1.0, "enabled": False},
    ],
    "alerts": {"windows_toast": True, "telegram": False},
}


def log(msg):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[GUARD {now}] {msg}", flush=True)


def load_guard_config():
    cfg = json.loads(json.dumps(DEFAULT_GUARD_CONFIG))
    if GUARD_CONFIG.exists():
        cfg.update(json.loads(GUARD_CONFIG.read_text(encoding="utf-8")))
    for r in cfg["rules"]:
        if r.get("type") not in RULE_TYPES:
            raise ValueError(f"rule {r.get('name')}: unknown type {r.get('type')} (use one of {sorted(RULE_TYPES)})")
        if r.get("action", "alert") not in ("alert", "sell"):
            raise ValueError(f"rule {r['name']}: action must be 'alert' or 'sell'")
        if not 0 < float(r.get("fraction", 1.0)) <= 1:
            raise ValueError(f"rule {r['name']}: fraction must be in (0, 1]")
        if r["type"].endswith("_window") and not r.get("window_min"):
            raise ValueError(f"rule {r['name']}: window rules need window_min")
    return cfg


def check_rules(rules, cs, price, hist, now):
    """Pure: which rules does this price trigger? cs = per-coin guard state, hist = deque[(time, price)]."""
    hits = []
    chg = price / cs["ref"] - 1
    for r in rules:
        if not r.get("enabled", True):
            continue
        name, kind, pct = r["name"], r["type"], float(r["pct"]) / 100
        last = cs["fired"].get(name)
        if kind.endswith("_window"):
            win = timedelta(minutes=float(r["window_min"]))
            if last and now - datetime.fromisoformat(last) < win:
                continue
            recent = [p for t, p in hist if t >= now - win] or [price]
            if kind == "drop_in_window":
                hi = max(recent)
                if price <= hi * (1 - pct):
                    hits.append((r, f"{r['window_min']}분 안에 고점 대비 {price / hi - 1:+.1%}"))
            else:
                lo = min(recent)
                if price >= lo * (1 + pct):
                    hits.append((r, f"{r['window_min']}분 안에 저점 대비 {price / lo - 1:+.1%}"))
            continue
        if last:
            continue
        if kind == "drop_from_ref" and chg <= -pct:
            hits.append((r, f"기준가 대비 {chg:+.1%}"))
        elif kind == "rise_from_ref" and chg >= pct:
            hits.append((r, f"기준가 대비 {chg:+.1%}"))
        elif kind == "drop_from_peak":
            armed = cs["peak"] >= cs["ref"] * (1 + float(r.get("arm_pct", 0)) / 100)
            if armed and price <= cs["peak"] * (1 - pct):
                hits.append((r, f"장중 고점 대비 {price / cs['peak'] - 1:+.1%} (기준가 대비 {chg:+.1%})"))
    return hits


class Alerter:
    def __init__(self, cfg):
        self.cfg = cfg.get("alerts", {})
        self.tg = {}
        if self.cfg.get("telegram") and ALERT_ENV.exists():
            for line in ALERT_ENV.read_text(encoding="utf-8").splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    k, v = line.split("=", 1)
                    self.tg[k.strip()] = v.strip()

    def __call__(self, title, msg):
        log(f"ALERT {title}: {msg}")
        if self.cfg.get("windows_toast") and os.name == "nt":
            try:
                ps = ("Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; "
                      "$n=New-Object System.Windows.Forms.NotifyIcon; "
                      "$n.Icon=[System.Drawing.SystemIcons]::Warning; $n.Visible=$true; "
                      "$n.ShowBalloonTip(15000,$env:GUARD_TITLE,$env:GUARD_MSG,'Warning'); "
                      "Start-Sleep 16; $n.Dispose()")
                env = dict(os.environ, GUARD_TITLE=title, GUARD_MSG=msg[:250])
                subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                                 env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except Exception as e:
                log(f"toast failed: {e}")
        if self.cfg.get("telegram"):
            tok, chat = self.tg.get("TELEGRAM_BOT_TOKEN"), self.tg.get("TELEGRAM_CHAT_ID")
            if not (tok and chat):
                log("telegram is on but guard_alert.env has no TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID")
                return
            try:
                requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                              data={"chat_id": chat, "text": f"[{title}]\n{msg}"}, timeout=10)
            except Exception as e:
                log(f"telegram failed: {e}")


class Guard:
    def __init__(self, live, client, state_file, guard_state_file, cfg, gcfg, alert, lock_timeout=10):
        self.live, self.client, self.cfg, self.gcfg, self.alert = live, client, cfg, gcfg, alert
        self.state_file, self.gs_file, self.lock_timeout = state_file, guard_state_file, lock_timeout
        self.mode = "GUARD_LIVE" if live else "GUARD_DRY"
        self.gs = json.loads(guard_state_file.read_text()) if guard_state_file.exists() \
            else {"ref_key": None, "coins": {}}
        maxwin = max([float(r.get("window_min", 0)) for r in gcfg["rules"]] + [1])
        self.hist_span = timedelta(minutes=maxwin)
        self.hist = {}
        self.last_beat = None
        self.waiting_logged = False

    def save(self):
        self.gs_file.write_text(json.dumps(self.gs, indent=2, ensure_ascii=False))

    def read_state(self):
        return json.loads(self.state_file.read_text())

    def step(self, now=None):
        now = now or datetime.now(timezone.utc)
        if not self.state_file.exists():
            if not self.waiting_logged:
                log(f"{self.state_file.name} 없음. live_trade.py가 먼저 한 번 실행돼야 감시를 시작합니다.")
                self.waiting_logged = True
            return
        st = self.read_state()
        holdings = {c: v for c, v in (st.get("holdings") or {}).items() if v > 0}
        key = st.get("ref_time") or "no_ref_time"
        if self.gs.get("ref_key") != key:
            self.gs = {"ref_key": key, "coins": {}}
            self.hist = {}
            self.save()
            log(f"새 기준 시점 {key}: 기준가를 다시 잡습니다.")
        if not holdings:
            return
        markets = [f"KRW-{c}" for c in holdings]
        prices = self.client.prices(markets)
        min_krw = self.cfg["min_order_krw"]
        status = []
        for c, vol in holdings.items():
            m = f"KRW-{c}"
            p = prices.get(m)
            if not p or vol * p < min_krw:
                continue
            cs = self.gs["coins"].get(c)
            if cs is None:
                ref = (st.get("ref_prices") or {}).get(m)
                if not ref:
                    ref = p
                    log(f"{c}: 장부에 기준가가 없어 현재가 {p:,.0f}원을 기준으로 씁니다.")
                cs = self.gs["coins"][c] = {"ref": ref, "peak": max(ref, p), "fired": {}}
                self.save()
            cs["peak"] = max(cs["peak"], p)
            h = self.hist.setdefault(c, deque())
            h.append((now, p))
            while h and h[0][0] < now - self.hist_span:
                h.popleft()
            status.append(f"{c} {p / cs['ref'] - 1:+.1%}")
            if cs.get("retry_after") and now < datetime.fromisoformat(cs["retry_after"]):
                continue
            hits = check_rules(self.gcfg["rules"], cs, p, h, now)
            if hits:
                self.act(c, m, p, cs, hits, now)
        if status and (self.last_beat is None
                       or now - self.last_beat >= timedelta(minutes=self.gcfg["heartbeat_min"])):
            log("감시 중 (기준가 대비): " + ", ".join(status))
            self.last_beat = now

    def act(self, c, m, p, cs, hits, now):
        names = "+".join(r["name"] for r, _ in hits)
        why = "; ".join(f"{r['name']}: {info}" for r, info in hits)
        sells = [r for r, _ in hits if r.get("action", "alert") == "sell"]
        text = f"{c} {p:,.0f}원 | {why}"
        if sells:
            frac = max(float(r.get("fraction", 1.0)) for r in sells)
            ok, detail = self.sell(c, m, p, frac, names)
            if ok is None:  # ledger busy (daily run in progress): try again next loop, nothing marked
                log(f"{c}: 장부 사용 중이라 다음 확인 때 다시 시도합니다 ({detail})")
                return
            if ok is False and "실패" in detail:
                cs["fails"] = cs.get("fails", 0) + 1
                if cs["fails"] < self.gcfg["max_sell_retries"]:
                    cs["retry_after"] = (now + timedelta(seconds=self.gcfg["retry_sec"])).isoformat()
                    self.save()
                    self.alert(f"매도 실패 {c}", f"{text}\n{detail}\n{self.gcfg['retry_sec']}초 뒤 다시 시도합니다.")
                    return
            text += f"\n{detail}"
        else:
            text += "\n알림만 (설정상 주문 없음)"
        for r, _ in hits:
            cs["fired"][r["name"]] = now.isoformat()
        cs.pop("retry_after", None)
        cs.pop("fails", None)
        self.save()
        self.alert(f"급변 감지 {c} ({names})", text)

    def sell(self, c, m, p, frac, names):
        """Returns (True, msg) sold, (False, msg) not sold, (None, msg) ledger busy."""
        try:
            with file_lock(self.state_file, timeout=self.lock_timeout):
                st = self.read_state()
                if st.get("halted"):
                    return False, "킬 스위치로 정지된 상태라 매도하지 않았습니다."
                held = st["holdings"].get(c, 0.0)
                vol = held * frac
                if (held - vol) * p < self.cfg["min_order_krw"]:
                    vol = held  # a remainder under the minimum order could never be sold later
                if self.live:
                    before = self.client.balances()
                    vol = min(vol, before.get(c, 0.0))
                if vol * p < self.cfg["min_order_krw"]:
                    return False, f"매도 금액 {vol * p:,.0f}원이 최소 주문 금액보다 작아 매도하지 않았습니다."
                order = {"market": m, "side": "ask", "volume": vol, "krw": vol * p, "price": p,
                         "target_weight": 0.0}
                if self.live:
                    try:
                        res = self.client.sell_market(m, vol)
                    except Exception as e:
                        self.write_log(st, order, names, f"ERROR {e}")
                        return False, f"매도 실패: {e}"
                    time.sleep(1.0)
                    L.apply_real_fills(st, before, self.client.balances(), [order])
                    result = f"ok uuid={res.get('uuid')}"
                    msg = f"실제 매도 {vol:.8f} {c} (약 {vol * p:,.0f}원, 보유의 {vol / held:.0%})"
                else:
                    L.simulate_fills(st, [order], self.cfg["upbit_fee"])
                    result = "dry_run"
                    msg = (f"DRY RUN: 매도했다고 가정 {vol:.8f} {c} (약 {vol * p:,.0f}원, 보유의 {vol / held:.0%}). "
                           "실제 주문은 나가지 않았습니다. 1단계라면 업비트 앱에서 직접 매도하세요.")
                self.state_file.write_text(json.dumps(st, indent=2))
                self.write_log(st, order, names, result)
                return True, msg
        except TimeoutError as e:
            return None, str(e)
        except Exception as e:
            return False, f"매도 실패: {e}"

    def write_log(self, st, order, names, result):
        new = not L.LOG.exists()
        with L.LOG.open("a", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=L.LOG_COLUMNS)
            if new:
                w.writeheader()
            w.writerow({"time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "decision_time_utc": st.get("last_decision"), "mode": self.mode,
                        "market": order["market"], "side": "ask", "krw": round(order["krw"]),
                        "volume": f"{order['volume']:.8f}", "price": order["price"],
                        "target_weight": "", "result": f"{names}: {result}"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="real sells (watches live_state.json)")
    ap.add_argument("--once", action="store_true", help="check once and exit")
    ap.add_argument("--test-alert", action="store_true", help="send a test alert and exit")
    a = ap.parse_args()
    cfg, gcfg = L.load_config(), load_guard_config()
    alert = Alerter(gcfg)
    if a.test_alert:
        alert("BTC Guard 테스트", "알림이 잘 오면 설정 완료입니다.")
        time.sleep(2)
        return

    inst = acquire_forever(INSTANCE)
    if inst is None:
        sys.exit("guard.py is already running (only one guard may run).")
    ak, sk = L.load_keys()
    if a.live and not (ak and sk):
        sys.exit("--live needs UPBIT_ACCESS_KEY / UPBIT_SECRET_KEY in upbit_keys.env")
    client = UpbitClient(ak, sk) if a.live else UpbitClient("", "")
    state_file = L.STATE if a.live else L.DRY_STATE
    g = Guard(a.live, client, state_file, GUARD_STATE if a.live else DRY_GUARD_STATE, cfg, gcfg, alert)
    on = [f"{r['name']}({r['type']} {r['pct']}% -> {r.get('action', 'alert')}"
          + (f" {float(r.get('fraction', 1)):.0%}" if r.get("action") == "sell" else "") + ")"
          for r in gcfg["rules"] if r.get("enabled", True)]
    log(f"mode={'LIVE' if a.live else 'DRY_RUN'} ledger={state_file.name} poll={gcfg['poll_sec']}s")
    log("rules: " + ", ".join(on))
    while True:
        try:
            g.step()
        except KeyboardInterrupt:
            raise
        except Exception as e:  # network hiccups must not kill the watcher
            log(f"check failed: {e}")
        if a.once:
            return
        time.sleep(gcfg["poll_sec"])


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("stopped")
