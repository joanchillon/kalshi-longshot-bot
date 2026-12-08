"""Backtest report: three maker fill models side by side (audit of the backtester, Dec 7 2026)."""
import os, sys, tempfile
os.environ.setdefault("ENGINE_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import backtest


def pick(no_price, result, through="", touch="", tape=True, typ="weather"):
    return dict(type=typ, no_price=no_price, fee=0, no_ask=no_price + 1, taker_fee=1, result=result,
                f0_through=through, f0_touch=touch, n_trades=5 if tape else "")


# fill weights
assert backtest.fill_weight(pick(96, "no", through=0.2, touch=0.1), "conservative") == 1.0
assert backtest.fill_weight(pick(96, "no", touch=0.1), "conservative") == 0.0
assert backtest.fill_weight(pick(96, "no", touch=0.1), "calibrated") == backtest.W_TOUCH_TAILS
assert backtest.fill_weight(pick(60, "no", touch=0.1), "calibrated") == backtest.W_TOUCH
assert backtest.fill_weight(pick(60, "no", touch=0.9), "calibrated") == 0.0          # after the 30 min life
assert backtest.fill_weight(pick(60, "no", through=2.0), "conservative") == 0.0
assert backtest.fill_weight(pick(60, "no"), "optimistic") == 1.0
assert backtest.fill_weight(pick(60, "no", tape=False), "calibrated") is None          # no trade tape

# the calibrated figure sits between conservative and optimistic when touched-only orders win
rows = [pick(96, "yes", through=0.1), pick(96, "no", touch=0.1), pick(96, "no", touch=0.2), pick(96, "no")]
cons, cal, opt = (backtest.maker_stats(rows, m) for m in backtest.FILL_MODELS)
assert cons["roi"] == -1.0 and cons["fill"] == 0.25
assert cons["roi"] < cal["roi"] < opt["roi"]
assert abs(cal["fill"] - (1 + 2 * backtest.W_TOUCH_TAILS) / 4) < 1e-9
assert abs(cal["breakeven"] - (-96 + 2 * backtest.W_TOUCH_TAILS * 4) / (1 + 2 * backtest.W_TOUCH_TAILS)) < 1e-9

# the report shows all three, and says n/a without the trade tape
md = backtest.summarize(rows, "x")
assert "maker conservative" in md and "maker calibrated" in md and "maker optimistic" in md
assert "n/a" in backtest.summarize([pick(96, "no", tape=False)], "y")

# columns from after the entry are flagged
assert backtest.is_future_field("f0_through") and backtest.is_future_field("vol_total")
assert backtest.is_future_field("mid_p6h") and not backtest.is_future_field("mid_m6h")
assert not backtest.is_future_field("pre_yes_6h") and not backtest.is_future_field("no_price")
# the selection rule never reads them: scrambling every after-entry column leaves the decision unchanged
for typ, model in (("weather", ""), ("financial", "veto"), ("financial", "ok"), ("crypto", "veto")):
    b = {k: "" for k in backtest.FIELDS}
    b.update(type=typ, model=model)
    before = backtest.live_rule(dict(b))
    for k in backtest.FIELDS:
        if backtest.is_future_field(k):
            b[k] = 99.0
    assert backtest.live_rule(b) == before
assert sum(backtest.is_future_field(k) for k in backtest.FIELDS) >= 20     # the flag covers the real columns
print("backtest fills ok")
