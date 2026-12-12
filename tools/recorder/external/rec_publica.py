"""Registrador comun de sombras de Kalshi (SK-5, SK-6): solo lectura de la API publica, sin cuenta.
Uso: python rec_publica.py <out_dir> [--every 600] [--series A,B,...]
Cada ciclo guarda, por serie, todos los mercados abiertos (una llamada por serie y pagina) en
<out_dir>/AAAA-MM-DD.jsonl (una linea por mercado y foto) y escribe <out_dir>/latido.txt.
Alarma: si el ciclo falla 2 veces seguidas escribe ALARMA.txt y para (nunca reintenta sin fin)."""
import argparse, datetime as dt, json, os, sys, time, urllib.request, urllib.error
API = "https://api.elections.kalshi.com/trade-api/v2/markets"
KEYS = ("ticker", "event_ticker", "status", "strike_type", "floor_strike", "cap_strike", "close_time",
        "yes_bid_dollars", "yes_ask_dollars", "no_bid_dollars", "no_ask_dollars",
        "yes_bid_size_fp", "yes_ask_size_fp", "volume_24h_fp", "volume_fp", "open_interest_fp")
HIGH = ("AUS CHI DEN LAX MIA NY PHIL TATL TBOS TDAL TDC TEWR THOU TLV TMIN TNOLA TOKC TPHX TSAN TSATX TSEA TSFO TTTN").split()


def get(url, tries=4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "research-reader"})
            return json.load(urllib.request.urlopen(req, timeout=30))
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500:
                raise
        except Exception:
            pass
        time.sleep(2 ** (i + 1))
    raise RuntimeError("API sin respuesta: " + url[-60:])


def snapshot(series):
    rows, cur = [], ""
    while True:
        d = get(f"{API}?series_ticker={series}&status=open&limit=200" + (f"&cursor={cur}" if cur else ""))
        rows += d.get("markets", [])
        cur = d.get("cursor")
        if not cur:
            return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out"); ap.add_argument("--every", type=int, default=600)
    ap.add_argument("--series", default=",".join(["KXHIGH" + s for s in HIGH] + ["KXBTC", "KXETH"]))
    a = ap.parse_args()
    series = [s for s in a.series.split(",") if s]
    os.makedirs(a.out, exist_ok=True)
    fails = 0
    while True:
        t0 = time.time()
        now = dt.datetime.now(dt.timezone.utc)
        n, bad = 0, []
        with open(os.path.join(a.out, now.strftime("%Y-%m-%d") + ".jsonl"), "a", encoding="utf-8") as f:
            for s in series:
                try:
                    for m in snapshot(s):
                        if s.startswith(("KXBTC", "KXETH")) and float(m.get("yes_bid_dollars") or 0) < 0.03:
                            continue   # rangos de crypto: solo con yes_bid >= 3c (ahorra espacio; la cota usa >= 8c)
                        f.write(json.dumps({"t": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "series": s,
                                            **{k: m.get(k) for k in KEYS}}) + "\n")
                        n += 1
                except Exception as e:
                    bad.append(f"{s}: {str(e)[:80]}")
                time.sleep(0.3)
        fails = fails + 1 if bad and n == 0 else 0
        open(os.path.join(a.out, "latido.txt"), "w").write(f"{now:%Y-%m-%dT%H:%M:%SZ} filas={n} series_fallidas={len(bad)}\n" + "\n".join(bad))
        if fails >= 2:
            open(os.path.join(a.out, "ALARMA.txt"), "w").write(f"{now:%Y-%m-%dT%H:%M:%SZ} dos ciclos seguidos sin datos; parado\n")
            sys.exit(1)
        time.sleep(max(5, a.every - (time.time() - t0)))


if __name__ == "__main__":
    main()

