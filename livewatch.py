"""
Live order guard over Kapp's WebSocket feed.

The every-minute guard in engine.guard() pulls a resting NO order once YES has
climbed GUARD_MOVE_C since we posted it. A minute is a long time: the real trade tape
showed that the orders which do get filled are mostly the ones informed YES buyers
wanted, which is what shrank weather from +1.1% (assumed fills) to +0.6% (real fills).

This listens to the live "ticker" channel for just the markets where we have a resting
order, and cancels within a second or two of YES rising. If anything here fails, the
minute guard keeps working exactly as before.
"""

import json
import threading
import time

try:
    import websocket          # pip package "websocket-client"
except ImportError:           # engine still runs without it, minute guard only
    websocket = None

import endpoints
WS_URL = endpoints.WS
WS_PATH = "/trade-api/ws/v2"


def _cents(v):
    try:
        return float(v) * 100
    except (TypeError, ValueError):
        return None


class LiveGuard:
    def __init__(self, make_client, kb):
        self.kb = kb
        self.make_client = make_client
        self.lock = threading.Lock()
        self.watch = {}            # ticker -> {"placed": mid when posted (c), "orders": [ids]}
        self.subscribed = set()
        self.sid = None
        self.ws = None
        self.next_id = 1
        self.logs = []             # log rows waiting for the server to write them (drain_logs)
        self.status = {"connected": False, "pulled": 0, "last_msg": 0.0, "error": None}

    # ------------------------------------------------------------ fed by the minute guard
    def set_watch(self, watch):
        with self.lock:
            self.watch = dict(watch)
        self._sync_subscription()

    def _send(self, cmd, params):
        with self.lock:
            mid, self.next_id = self.next_id, self.next_id + 1
        if self.ws:
            self.ws.send(json.dumps({"id": mid, "cmd": cmd, "params": params}))

    def _sync_subscription(self):
        if not self.ws or not self.status["connected"]:
            return
        with self.lock:
            want = set(self.watch)
            add, drop = want - self.subscribed, self.subscribed - want
        try:
            if self.sid is None:
                if want:
                    self._send("subscribe", {"channels": ["ticker"], "market_tickers": sorted(want)})
                    self.subscribed = set(want)
                return
            if add:
                self._send("update_subscription", {"sid": self.sid, "market_tickers": sorted(add),
                                                   "action": "add_markets"})
            if drop:
                self._send("update_subscription", {"sid": self.sid, "market_tickers": sorted(drop),
                                                   "action": "delete_markets"})
            self.subscribed = want
        except Exception as e:
            self.status["error"] = f"sync: {e}"

    # ------------------------------------------------------------ messages
    def _on_open(self, ws):
        self.status["connected"] = True
        self.status["error"] = None          # an old error would look like a live problem
        self.sid = None
        self.subscribed = set()
        self._sync_subscription()

    def _on_message(self, ws, raw):
        self.status["last_msg"] = time.time()
        try:
            data = json.loads(raw)
        except ValueError:
            return
        kind = data.get("type")
        msg = data.get("msg") or {}
        if kind == "subscribed" and msg.get("channel") == "ticker":
            self.sid = msg.get("sid")
            return
        if kind != "ticker":
            return
        t = msg.get("market_ticker")
        yb, ya = _cents(msg.get("yes_bid_dollars")), _cents(msg.get("yes_ask_dollars"))
        if t is None or not yb or not ya:
            return
        with self.lock:
            w = self.watch.get(t)
        if not w or w.get("placed") is None:
            return
        if (yb + ya) / 2 - float(w["placed"]) >= self.kb.GUARD_MOVE_C:
            self._pull(t, w)

    def _log(self, row):
        """Queued, not written: the server writes these under its sync lock (drain_logs)."""
        with self.lock:
            self.logs.append(row)

    def drain_logs(self):
        with self.lock:
            rows, self.logs = getattr(self, "logs", []), []
        return rows

    def _pull(self, t, w):
        with self.lock:
            if t not in self.watch:
                return
            del self.watch[t]
        why = "live guard: YES rising"
        k = self.make_client()
        for oid in w.get("orders", []):
            if self.kb.DRY_RUN:
                self._log(["would_cancel", t, "", "", "", "", why])
                continue
            try:
                k.req("DELETE", f"/portfolio/events/orders/{oid}", params={"market_ticker": t})
                self._log(["cancel", t, "", "", "", "", why])
                self.status["pulled"] += 1
            except Exception as e:
                self.status["error"] = f"cancel {t}: {str(e)[:120]}"

    def _on_close(self, ws, *args):
        self.status["connected"] = False

    def _on_error(self, ws, err):
        self.status["error"] = str(err)[:200]

    # ------------------------------------------------------------ loop
    def run(self):
        if websocket is None:
            self.status["error"] = "websocket-client not installed: minute guard only"
            return
        while True:
            try:
                headers = self.make_client()._headers("GET", WS_PATH)
                headers.pop("Content-Type", None)
                self.ws = websocket.WebSocketApp(
                    WS_URL, header=[f"{k}: {v}" for k, v in headers.items()],
                    on_open=self._on_open, on_message=self._on_message,
                    on_close=self._on_close, on_error=self._on_error)
                self.ws.run_forever(ping_interval=20, ping_timeout=10)
            except Exception as e:
                self.status["error"] = f"run: {str(e)[:200]}"
            self.status["connected"] = False
            time.sleep(10)                 # reconnect
