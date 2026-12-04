"""Production lease: only the named host may send orders; anything unclear blocks orders."""
import os, sys, json, tempfile
os.environ.setdefault("ENGINE_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import engine as kb

d = tempfile.mkdtemp(); lease = os.path.join(d, "lease.json")
def setup(owner=None, host="oracle", required=True, broken=False):
    kb.LEASE_REQUIRED, kb.HOST_ID, kb.LEASE_FILE = required, host, lease
    kb._lease.update(t=0, ok=False)
    if broken:
        open(lease, "w").write("{not json")
    elif owner is None:
        os.path.exists(lease) and os.remove(lease)
    else:
        json.dump({"owner": owner}, open(lease, "w"))

setup("oracle"); assert kb.lease_ok()
setup("render"); assert not kb.lease_ok()                 # other owner
setup(None); assert not kb.lease_ok()                     # missing lease
setup(broken=True); assert not kb.lease_ok()              # unreadable lease
setup("oracle", host=""); assert not kb.lease_ok()        # host name not set
setup("render", required=False); assert kb.lease_ok()     # off by default: today's behaviour

# the client refuses order POSTs without the lease, before any network call; cancels still go out
class S:
    calls = []
    def request(self, method, url, **k):
        S.calls.append((method, url))
        class R: status_code = 200; text = "{}"
        R.json = lambda self=None: {}
        return R()
k = kb.Kapp.__new__(kb.Kapp); k.s = S(); k._headers = lambda m, p: {}
setup("render")
try:
    k.req("POST", "/portfolio/events/orders", body={"x": 1}); raise SystemExit("order went out without lease")
except RuntimeError as e:
    assert "lease" in str(e)
assert not S.calls
k.req("DELETE", "/portfolio/events/orders/abc")
assert S.calls and S.calls[-1][0] == "DELETE"
print("lease ok")
