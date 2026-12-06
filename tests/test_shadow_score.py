import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "analysis"))
import shadow_late_favorites_score as s

# offline: two strikes of one event (count as one event), one other event that lost, one unsettled
rows = [{"ticker": "KXBTCD-26DEC0617-T1", "category": "Crypto", "would_pay_c": "95"},
        {"ticker": "KXBTCD-26DEC0617-T2", "category": "Crypto", "would_pay_c": "96"},
        {"ticker": "KXCPI-26DEC-T3", "category": "Economics", "would_pay_c": "97"},
        {"ticker": "KXX-1-A", "category": "Politics", "would_pay_c": "95"}]
res = {"KXBTCD-26DEC0617-T1": "yes", "KXBTCD-26DEC0617-T2": "yes", "KXCPI-26DEC-T3": "no"}
pm, pe, pending = s.score(rows, get_result=res.get)
assert pending == 1 and len(pm) == 3 and len(pe) == 2, (pending, len(pm), len(pe))
assert abs(s.fee_c(95) - 0.4) < 1e-9                       # ceil(0.07*5*.95*.05*100) = 2c over 5 contracts
btc = [e for e in pe if e["event"] == "KXBTCD-26DEC0617"][0]
assert btc["roi"] > 0 and not btc["loss"]
cpi = [e for e in pe if e["cat"] == "Economics"][0]
assert cpi["loss"] and cpi["roi"] < -0.99
text = s.report(pm, pe, pending)
assert "events: 2" in text and "| Crypto | 1 | 2 |" in text, text
print("All shadow score checks passed.")
