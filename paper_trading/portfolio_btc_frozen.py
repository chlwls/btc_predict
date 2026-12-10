"""FROZEN single-coin portfolio (BTC_TREND) for the live bot. Do not edit.

Frozen on 2026-12-10, chosen after V8/V9: on a survivorship-free test the frozen trend
rule on BTC alone (dev Sharpe 1.06, MDD -43%) beat the multi-coin version (0.67, -38%).
Same interface as portfolio_frozen.py; the per-coin rule is strategy_frozen.py, unchanged,
so this is exactly what paper_trade.py has been paper trading since 2026-10-07.
"""

import numpy as np

import strategy_frozen as S

UNIVERSE = ["BTCUSDT"]
LOW_COST = {"BTCUSDT": 0.0015}
DEFAULT_COST = 0.0015


def cost(symbol):
    return LOW_COST.get(symbol, DEFAULT_COST)


def decide(units, targets):
    """units/targets: dict symbol -> float (target NaN = no valid signal). Returns (new_units, weights)."""
    new_units = {}
    for s in UNIVERSE:
        t = targets.get(s, np.nan)
        new_units[s] = 0.0 if np.isnan(t) else S.next_position(units.get(s, 0.0), t)
    return new_units, dict(new_units)
