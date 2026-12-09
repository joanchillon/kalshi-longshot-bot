"""Registrador del libro de Kalshi para los shadows de research (v2, 7 dic 2026).

Sirve a: incentivos de liquidez (LIP), late favorites como maker, Candidate 2 de weather tails
(2c mas barata, vida larga) y la prueba del "enfoque profesional" (research/registro/ en Casino).

Solo API publica, sin claves, nunca envia ordenes. NADA DE DEPORTES: solo se guardan mercados y
operaciones de series con categoria conocida y distinta de "Sports".

Universo de libros (se recalcula en cada listado):
  - mercados con programa LIP activo (no deportivos);
  - temperatura KXHIGH*/KXLOW* abiertos que cierran en <= 72 h (los tails que ve el motor);
  - candidatos a late favorites: cierran en <= 7 h y YES ask o NO ask entre 90 y 99c.
Cada SCAN_SEC (180 s):
  books/<dia>/books_<sello>.jsonl.gz    libro completo de cada mercado del universo
  trades/<dia>/trades_<sello>.jsonl.gz  operaciones publicas nuevas no deportivas (sin parlays KXMVE*
                                        ni cripto de 15 min *15M)
Cada LIST_SEC (900 s):
  listing/<dia>/listing_<sello>.json.gz  mercados abiertos que cierran en <= 72 h (no deportivos,
                                         sin parlays): mejor bid/ask, volumen, cierre
Cada hora: programs/<dia>/programs_<sello>.json.gz (tabla de incentivos por mercado) y
           markets/<dia>/markets_<sello>.json.gz (metadatos de los mercados LIP)
Al ver series nuevas: series/series_<sello>.json.gz (categorias)
Fotos y huecos (append-only, nunca se reescriben ni se rellenan):
  scans/scans_<dia>.csv  una fila por scan: inicio, fin, ok, libros, trades, error
  gaps.csv               cada intervalo sin scan correcto de mas de 1,5 x SCAN_SEC (reinicio,
                         corte de red, proceso parado), detectado al arrancar o tras un fallo
Todo archivo de datos es nuevo (modo 'x'); status.json y state.json se reescriben (no son datos).
Una sola instancia (candado). Reanuda solo: punto de lectura de trades en state.json.
"""
import csv, datetime as dt, gzip, json, logging, logging.handlers, msvcrt, os, sys, time
import requests

API = "https://api.elections.kalshi.com/trade-api/v2"
ROOT = os.environ.get("LIP_REC_DIR", r"D:\Research\kalshi\data\lip_recorder")
SCAN_SEC = int(os.environ.get("LIP_REC_SCAN_SEC", "180"))
LIST_SEC, PROG_SEC, SERIES_SEC = 900, 3600, 86400
WX_PREFIX = ("KXHIGH", "KXLOW", "KXRAIN")          # v2.2: + lluvia (K-BOOK; el motor tambien opera KXRAIN)
BOOK_ROOT = os.environ.get("BOOK_ROOT", r"D:\Research\kalshi\data\raw")   # K-BOOK: <raw>/book/<dia>/book_<sello>.jsonl.gz
LATE_H, LIST_H, FAV_MIN, FAV_MAX = 7, 72, 90, 99
MIN_GAP = 0.12
VERSION = "v2.2"
S = requests.Session()
S.headers["User-Agent"] = "research-recorder"
log = logging.getLogger("rec")
_last_call = [0.0]


def now():
    return dt.datetime.now(dt.timezone.utc)


def get(path, params=None):
    for i in range(10):
        wait = _last_call[0] + MIN_GAP - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        try:
            r = S.get(API + path, params=params, timeout=40)
        except requests.RequestException as e:
            log.warning("red %s: %s", path, str(e)[:120]); time.sleep(min(60, 2 ** i)); continue
        if r.status_code == 429:
            time.sleep(float(r.headers.get("x-ratelimit-reset") or r.headers.get("Retry-After") or 3) + 0.5); continue
        if r.status_code >= 500:
            time.sleep(min(60, 2 ** i)); continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("sin respuesta: " + path)


def write_new(kind, stamp, payload, jsonl=False, root=None):
    """Escribe un archivo NUEVO; nunca sobrescribe."""
    root = root or ROOT
    d = os.path.join(root, kind) if kind == "series" else os.path.join(root, kind, stamp[:8])
    os.makedirs(d, exist_ok=True)
    ext = ".jsonl.gz" if jsonl else ".json.gz"
    base = os.path.join(d, f"{kind}_{stamp}")
    for n in range(100):
        path = base + (f"_{n}" if n else "") + ext
        try:
            f = open(path, "xb")
        except FileExistsError:
            continue
        with f, gzip.GzipFile(fileobj=f, mode="wb") as g:
            if jsonl:
                for row in payload:
                    g.write((json.dumps(row, separators=(",", ":")) + "\n").encode())
            else:
                g.write(json.dumps(payload, separators=(",", ":")).encode())
        return path
    raise RuntimeError("no hay nombre libre para " + base)


def append_csv(path, fields, row):
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if new:
            w.writeheader()
        w.writerow(row)


def atomic_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, default=str)
    os.replace(tmp, path)


def series_of(ticker):
    return (ticker or "").split("-")[0]


def ts(s):
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def cents(m, k):
    v = m.get(k + "_dollars")
    if v not in (None, ""):
        try:
            return float(v) * 100
        except ValueError:
            pass
    v = m.get(k)
    return float(v) if isinstance(v, (int, float)) else None


def paged(path, key, params):
    cur = None
    while True:
        p = dict(params)
        if cur:
            p["cursor"] = cur
        d = get(path, p)
        items = d.get(key) or []
        yield from items
        cur = d.get("next_cursor") or d.get("cursor")
        if not cur or not items:
            return


class Recorder:
    def __init__(self):
        self.st_path = os.path.join(ROOT, "state.json")
        self.state = json.load(open(self.st_path, encoding="utf-8")) if os.path.exists(self.st_path) else {}
        self.cats = self.state.get("cats") or {}
        self.cats_t = self.prog_t = self.list_t = 0.0
        self.lip, self.listed, self.universe = set(), set(), []

    def ensure_cats(self, series, stamp, force=False):
        missing = sorted(s for s in series if s and (force or s not in self.cats))
        if not missing:
            return
        for s in missing:
            try:
                self.cats[s] = get(f"/series/{s}")["series"].get("category") or "?"
            except Exception as e:
                log.warning("serie %s: %s", s, str(e)[:100]); self.cats[s] = "?"
        write_new("series", stamp, {"fetched_utc": now().isoformat(), "categories": self.cats})

    def ok_series(self, s):
        return self.cats.get(s) not in (None, "?", "Sports")      # nada de deportes, ni desconocidas

    def refresh_programs(self, stamp):
        progs = list(paged("/incentive_programs", "incentive_programs", {"status": "active", "type": "liquidity", "limit": 10000}))
        self.ensure_cats({p.get("series_ticker") for p in progs}, stamp, force=time.time() - self.cats_t >= SERIES_SEC)
        if time.time() - self.cats_t >= SERIES_SEC:
            self.cats_t = time.time()
        progs = [p for p in progs if self.ok_series(p.get("series_ticker"))]
        write_new("programs", stamp, {"fetched_utc": now().isoformat(), "programs": progs})
        self.lip = {p["market_ticker"] for p in progs if p.get("market_ticker")}
        meta = []
        lst = sorted(self.lip)
        for i in range(0, len(lst), 100):
            meta += get("/markets", {"tickers": ",".join(lst[i:i + 100]), "limit": 1000}).get("markets", [])
        write_new("markets", stamp, {"fetched_utc": now().isoformat(), "markets": [
            {k: m.get(k) for k in ("ticker", "event_ticker", "status", "open_time", "close_time",
                                   "expected_expiration_time", "result", "tick_size", "price_level_structure")}
            for m in meta]})
        self.prog_t = time.time()
        log.info("programas LIP no deportivos: %d mercados", len(self.lip))

    def refresh_listing(self, stamp):
        t = int(time.time())
        rows = list(paged("/markets", "markets", {"status": "open", "limit": 1000, "min_close_ts": t,
                                                  "max_close_ts": t + LIST_H * 3600, "mve_filter": "exclude"}))
        self.ensure_cats({series_of(m.get("event_ticker")) for m in rows}, stamp)
        rows = [m for m in rows if self.ok_series(series_of(m.get("event_ticker")))]
        write_new("listing", stamp, {"fetched_utc": now().isoformat(), "markets": rows})
        keep = set()
        for m in rows:
            if m.get("event_ticker", "").startswith(WX_PREFIX):
                keep.add(m["ticker"]); continue
            c = ts(m.get("close_time"))
            if c is None or c - t > LATE_H * 3600:
                continue
            ya, na = cents(m, "yes_ask"), cents(m, "no_ask")
            if any(x is not None and FAV_MIN <= x <= FAV_MAX for x in (ya, na)):
                keep.add(m["ticker"])
        self.listed = keep
        self.list_t = time.time()
        log.info("listado: %d no deportivos, %d weather/late en universo", len(rows), len(keep))

    def scan(self, stamp):
        if time.time() - self.prog_t >= PROG_SEC or not self.lip:
            self.refresh_programs(stamp)
        if time.time() - self.list_t >= LIST_SEC:
            self.refresh_listing(stamp)
        self.universe = sorted(self.lip | self.listed)
        books = []
        for i in range(0, len(self.universe), 100):
            tstamp = now().isoformat()
            d = get("/markets/orderbooks", [("tickers", x) for x in self.universe[i:i + 100]])
            books += [{"t": tstamp, "ob": ob} for ob in d.get("orderbooks", [])]
        write_new("books", stamp, books, jsonl=True)
        # K-BOOK: copia solo weather de la MISMA respuesta (sin llamadas extra a la API), inmutable
        wx = [b for b in books if series_of((b.get("ob") or {}).get("ticker")).startswith(WX_PREFIX)]
        if wx:
            write_new("book", stamp, wx, jsonl=True, root=BOOK_ROOT)
        min_ts = int(self.state.get("trades_min_ts") or (time.time() - SCAN_SEC))
        max_ts, trades, unknown = min_ts, [], set()
        raw = list(paged("/markets/trades", "trades", {"limit": 1000, "min_ts": min_ts}))
        unknown = {series_of(tr.get("ticker")) for tr in raw
                   if not series_of(tr.get("ticker")).startswith("KXMVE")} - set(self.cats)
        if unknown:
            self.ensure_cats(unknown, stamp)
        for tr in raw:
            tt = ts(tr.get("created_time"))
            if tt:
                max_ts = max(max_ts, int(tt))
            sr = series_of(tr.get("ticker"))
            if self.ok_series(sr) and not sr.startswith("KXMVE") and not sr.endswith("15M"):
                trades.append(tr)       # sin parlays (pueden llevar deportes) ni cripto de 15 min
        write_new("trades", stamp, trades, jsonl=True)
        # min_ts = segundo de la ultima operacion: se solapa 1 s; duplicados por trade_id al analizar
        self.state.update({"trades_min_ts": max_ts, "cats": self.cats})
        return len(books), len(trades)


def main():
    os.makedirs(ROOT, exist_ok=True)
    lockf = open(os.path.join(ROOT, "recorder.lock"), "a+")
    try:
        msvcrt.locking(lockf.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        print("ya hay otro registrador en marcha; salgo"); return 0
    h = logging.handlers.RotatingFileHandler(os.path.join(ROOT, "recorder.log"), maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    fmt = logging.Formatter("%(asctime)sZ %(levelname)s %(message)s"); fmt.converter = time.gmtime
    h.setFormatter(fmt)
    log.addHandler(h); log.setLevel(logging.INFO)
    R = Recorder()
    gaps = os.path.join(ROOT, "gaps.csv")
    GF = ["gap_start_utc", "gap_end_utc", "minutes", "reason"]
    last_ok = R.state.get("last_ok_end_utc")
    log.info("arranque %s pid %s, ultimo scan correcto %s", VERSION, os.getpid(), last_ok)
    if last_ok:
        append_csv(gaps, GF, {"gap_start_utc": last_ok, "gap_end_utc": now().isoformat(),
                              "minutes": round((time.time() - ts(last_ok)) / 60, 1), "reason": "registrador parado (reinicio, cierre o caida)"})
    else:
        append_csv(gaps, GF, {"gap_start_utc": "", "gap_end_utc": now().isoformat(), "minutes": "", "reason": f"primer arranque {VERSION}"})
    SF = ["scan_start_utc", "scan_end_utc", "ok", "books", "trades", "universe", "version", "error"]
    while True:
        t0 = time.time(); start = now(); stamp = start.strftime("%Y%m%dT%H%M%SZ"); err = None; nb = nt = 0
        try:
            nb, nt = R.scan(stamp)
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:300]}"
            log.exception("scan %s fallo", stamp)
        end = now()
        os.makedirs(os.path.join(ROOT, "scans"), exist_ok=True)
        append_csv(os.path.join(ROOT, "scans", f"scans_{stamp[:8]}.csv"), SF, {"scan_start_utc": start.isoformat(), "scan_end_utc": end.isoformat(), "ok": int(err is None),
                        "books": nb, "trades": nt, "universe": len(R.universe), "version": VERSION, "error": err or ""})
        if err is None:
            prev = R.state.get("last_ok_end_utc")
            if prev and time.time() - ts(prev) > 1.5 * SCAN_SEC + (end - start).total_seconds():
                append_csv(gaps, GF, {"gap_start_utc": prev, "gap_end_utc": start.isoformat(),
                                      "minutes": round((start.timestamp() - ts(prev)) / 60, 1), "reason": "scans fallidos o lentos"})
            R.state["last_ok_end_utc"] = end.isoformat()
            atomic_json(R.st_path, R.state)
            log.info("scan %s: libros %d, trades %d, %.0f s", stamp, nb, nt, time.time() - t0)
        atomic_json(os.path.join(ROOT, "status.json"), {"version": VERSION, "last_attempt_utc": stamp,
                    "last_ok_end_utc": R.state.get("last_ok_end_utc"), "error": err, "universe": len(R.universe), "pid": os.getpid()})
        if os.environ.get("LIP_REC_ONCE") == "1":
            return 0 if err is None else 1
        time.sleep(max(5, SCAN_SEC - (time.time() - t0)))


if __name__ == "__main__":
    sys.exit(main())
