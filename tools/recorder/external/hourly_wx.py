"""Registrador de research de los mercados HORARIOS de temperatura de Kalshi y del Kalshi Weather Index (v1, 7 dic 2026).

Pedido: Investigador -> Coordinador (informes/investigador/2026-12-07_kalshi_horarios_indice.md), "solo medir".
Solo API publica, sin claves, nunca envia ordenes. Operar estos mercados seria una estrategia nueva (sí de Joan).

Cada minuto (SCAN_SEC):
  index/<dia>/index_<sello>.jsonl.gz   /live_data/weather/<ciudad>?last_sec=900&detailed=true de cada ciudad
                                       (se solapa a proposito: el indice llega con ~5 min de retraso; dedup por t al analizar)
  book/<dia>/book_<sello>.jsonl.gz     libro de cada mercado horario abierto (series con frequency=hourly en Climate and Weather)
Cada LIST_SEC (600 s): listing/<dia>/listing_<sello>.json.gz  mercados horarios abiertos (umbral, cierre, bid/ask, volumen)
Las operaciones publicas de estos mercados ya las guarda el registrador LIP (data/lip_recorder/trades, todo lo no deportivo).
Todo archivo es nuevo (modo 'x'), nunca se reescribe. Huecos en gaps.csv; scans en scans/. Una sola instancia (candado).
Se para solo al llegar a END_UTC (14 dias). Raiz: D:\\Research\\kalshi\\data\\raw\\hourly_wx
"""
import csv, datetime as dt, gzip, json, logging, logging.handlers, msvcrt, os, sys, time
import requests

API = "https://api.elections.kalshi.com/trade-api/v2"
ROOT = os.environ.get("HWX_DIR", os.path.join("D:" + os.sep, "Research", "kalshi", "data", "raw", "hourly_wx"))
SCAN_SEC, LIST_SEC = 60, 600
END_UTC = os.environ.get("HWX_END", "2027-06-01T19:30:00+00:00")
CITIES = ["nyc", "miami", "la-coastal", "chicago", "greater-boston", "dfw", "houston", "phl-delaware-valley",
          "puget-sound", "sf-bay", "southeast-michigan", "kansas-city", "minneapolis-st-paul"]
MIN_GAP = 0.25
VERSION = "v1"
S = requests.Session()
S.headers["User-Agent"] = "research-recorder"
log = logging.getLogger("hwx")
_last = [0.0]


def now():
    return dt.datetime.now(dt.timezone.utc)


def get(path, params=None):
    for i in range(8):
        w = _last[0] + MIN_GAP - time.time()
        if w > 0:
            time.sleep(w)
        _last[0] = time.time()
        try:
            r = S.get(API + path, params=params, timeout=40)
        except requests.RequestException as e:
            log.warning("red %s: %s", path, str(e)[:120]); time.sleep(min(60, 2 ** i)); continue
        if r.status_code == 429:
            time.sleep(float(r.headers.get("Retry-After") or 3) + 1); continue
        if r.status_code >= 500:
            time.sleep(min(60, 2 ** i)); continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("sin respuesta: " + path)


def write_new(kind, stamp, payload, jsonl=False):
    d = os.path.join(ROOT, kind, stamp[:8])
    os.makedirs(d, exist_ok=True)
    base = os.path.join(d, f"{kind}_{stamp}")
    ext = ".jsonl.gz" if jsonl else ".json.gz"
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


class Recorder:
    def __init__(self):
        self.series, self.tickers, self.list_t, self.series_t = [], [], 0.0, 0.0

    def refresh_listing(self, stamp):
        if time.time() - self.series_t > 86400 or not self.series:
            ss = get("/series", {"category": "Climate and Weather"}).get("series", [])
            self.series = sorted(s["ticker"] for s in ss if s.get("frequency") == "hourly"
                                 and ("TEMP" in s["ticker"] or s["ticker"].startswith("KXHIGH")))   # sin terremotos
            self.series_t = time.time()
        rows = []
        for s in self.series:
            rows += get("/markets", {"series_ticker": s, "status": "open", "limit": 1000}).get("markets", [])
        write_new("listing", stamp, {"fetched_utc": now().isoformat(), "series": self.series, "markets": rows})
        self.tickers = sorted(m["ticker"] for m in rows)
        self.list_t = time.time()

    def scan(self, stamp):
        if time.time() - self.list_t >= LIST_SEC:
            self.refresh_listing(stamp)
        idx = []
        for c in CITIES:
            t = now().isoformat()
            try:
                idx.append({"t": t, "city": c, "d": get(f"/live_data/weather/{c}", {"last_sec": 900, "detailed": "true"})})
            except Exception as e:
                idx.append({"t": t, "city": c, "error": str(e)[:200]})
        write_new("index", stamp, idx, jsonl=True)
        books = []
        for i in range(0, len(self.tickers), 100):
            t = now().isoformat()
            d = get("/markets/orderbooks", [("tickers", x) for x in self.tickers[i:i + 100]])
            books += [{"t": t, "ob": ob} for ob in d.get("orderbooks", [])]
        if books:
            write_new("book", stamp, books, jsonl=True)
        return len(idx), len(books)


def main():
    os.makedirs(ROOT, exist_ok=True)
    lockf = open(os.path.join(ROOT, "recorder.lock"), "a+")
    try:
        msvcrt.locking(lockf.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return 0
    end = dt.datetime.fromisoformat(END_UTC)
    if now() >= end:
        return 0
    h = logging.handlers.RotatingFileHandler(os.path.join(ROOT, "recorder.log"), maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    fmt = logging.Formatter("%(asctime)sZ %(levelname)s %(message)s"); fmt.converter = time.gmtime
    h.setFormatter(fmt); log.addHandler(h); log.setLevel(logging.INFO)
    st_path = os.path.join(ROOT, "status.json")
    last_ok = (json.load(open(st_path)) if os.path.exists(st_path) else {}).get("last_ok_end_utc")
    GF = ["gap_start_utc", "gap_end_utc", "minutes", "reason"]
    append_csv(os.path.join(ROOT, "gaps.csv"), GF, {"gap_start_utc": last_ok or "", "gap_end_utc": now().isoformat(),
               "minutes": round((now() - dt.datetime.fromisoformat(last_ok)).total_seconds() / 60, 1) if last_ok else "",
               "reason": "registrador parado (reinicio, cierre o caida)" if last_ok else f"primer arranque {VERSION}"})
    log.info("arranque %s pid %s", VERSION, os.getpid())
    R = Recorder()
    SF = ["scan_start_utc", "scan_end_utc", "ok", "cities", "books", "markets", "error"]
    while now() < end:
        t0 = time.time(); start = now(); stamp = start.strftime("%Y%m%dT%H%M%SZ"); err = None; ni = nb = 0
        try:
            ni, nb = R.scan(stamp)
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:300]}"; log.exception("scan %s", stamp)
        os.makedirs(os.path.join(ROOT, "scans"), exist_ok=True)
        append_csv(os.path.join(ROOT, "scans", f"scans_{stamp[:8]}.csv"), SF,
                   {"scan_start_utc": start.isoformat(), "scan_end_utc": now().isoformat(), "ok": int(err is None),
                    "cities": ni, "books": nb, "markets": len(R.tickers), "error": err or ""})
        if err is None:
            last_ok = now().isoformat()
        atomic_json(st_path, {"version": VERSION, "last_attempt_utc": stamp, "last_ok_end_utc": last_ok, "error": err,
                              "markets": len(R.tickers), "series": R.series, "end_utc": END_UTC, "pid": os.getpid()})
        if os.environ.get("HWX_ONCE") == "1":
            return 0 if err is None else 1
        time.sleep(max(5, SCAN_SEC - (time.time() - t0)))
    log.info("fin de la campana (%s)", END_UTC)
    return 0


if __name__ == "__main__":
    sys.exit(main())
