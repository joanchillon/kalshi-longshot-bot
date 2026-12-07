"""K-EXT P1/P2 (opcion A, aprobada por Joan): tablas resumen del dataset publico de Jon Becker, solo Kalshi.

Corre en GitHub Actions (becker.yml), sin secrets ni commits. Lee los parquet ya extraidos de data/kalshi/
y escribe tablas agregadas pequenas (parquet) + manifest.json. Nada se ejecuta en vivo; todo es BACKTEST.

Unidad: operacion ponderada por contratos. Cada operacion se guarda una vez, por el lado del taker;
el papel maker es la contraparte (compra el otro lado a 100 - precio), asi que taker YES a p y maker NO
a 100 - p son la misma fila (espejos: se calculan en local, nunca se cuentan dos veces).
Agregado por evento (t por evento y topes por evento se calculan en local) y por fecha de cierre.

Columnas del futuro: ninguna. Volumen previo = contratos del mismo mercado ANTES de la operacion;
movimiento previo = precio de la operacion anterior menos el de la ultima de hace >= 24 h; tiempo al cierre
con close_time (conocido de antemano). El volumen final NO se usa.

  python tools/becker_cubes.py <dir_con_data_kalshi> <out_dir>
"""
import glob, json, os, sys, time, hashlib, platform

import duckdb

src, out = sys.argv[1], sys.argv[2]
os.makedirs(out, exist_ok=True)
t0 = time.time()
man = dict(task="K-EXT Becker opcion A", result_type="BACKTEST (dataset historico publico)", src=src,
           python=platform.python_version(), duckdb=duckdb.__version__,
           code_sha256=hashlib.sha256(open(__file__, "rb").read()).hexdigest())


def find(kind):
    pats = [os.path.join(src, "**", f"{kind}*", "**", "*.parquet"), os.path.join(src, "**", f"*{kind}*.parquet")]
    files = sorted({f for p in pats for f in glob.glob(p, recursive=True)})
    return files


tr_files, mk_files = find("trades"), find("markets")
man["files"] = dict(trades=len(tr_files), markets=len(mk_files),
                    bytes=sum(os.path.getsize(f) for f in tr_files + mk_files))
if not tr_files or not mk_files:
    print("ARBOL:", [os.path.relpath(p, src) for p in glob.glob(os.path.join(src, "**"), recursive=True)][:200])
    sys.exit("no encuentro parquet de trades o markets")

tmp = os.environ.get("DUCK_TMP", os.path.join(out, "..", "ducktmp"))
os.makedirs(tmp, exist_ok=True)
con = duckdb.connect(os.path.join(tmp, "work.duckdb"))
con.execute(f"SET temp_directory='{tmp}'; SET memory_limit='{os.environ.get('DUCK_MEM', '11GB')}'; SET preserve_insertion_order=false")
try:
    con.execute("INSTALL icu; LOAD icu")
    icu = True
except Exception as e:  # sin ICU: hora y dia en UTC-5 fijo (declarado en el manifiesto)
    print("sin ICU:", e); icu = False
man["hora_et"] = "America/New_York (ICU)" if icu else "UTC-5 fijo (sin ICU)"

con.execute(f"CREATE VIEW tr_raw AS SELECT * FROM read_parquet({tr_files!r}, union_by_name=true)")
con.execute(f"CREATE VIEW mk_raw AS SELECT * FROM read_parquet({mk_files!r}, union_by_name=true)")
tcols = [r[0] for r in con.execute("DESCRIBE tr_raw").fetchall()]
mcols = [r[0] for r in con.execute("DESCRIBE mk_raw").fetchall()]
man["schema"] = dict(trades=con.execute("DESCRIBE tr_raw").fetchall(), markets=con.execute("DESCRIBE mk_raw").fetchall())
print(json.dumps(man["schema"], default=str)[:3000], flush=True)


def pick(cols, *names):
    for n in names:
        if n in cols:
            return n
    sys.exit(f"falta columna: una de {names} en {cols}")


T = dict(tk=pick(tcols, "ticker", "market_ticker"), cnt=pick(tcols, "count", "count_fp", "size", "contracts"),
         yp=pick(tcols, "yes_price", "yes_price_cents", "yes_price_dollars", "price"),
         side=pick(tcols, "taker_side", "side"), ts=pick(tcols, "created_time", "created_at", "ts", "timestamp"))
M = dict(tk=pick(mcols, "ticker", "market_ticker"), ev=pick(mcols, "event_ticker", "event"),
         res=pick(mcols, "result"), close=pick(mcols, "close_time", "close_ts", "expiration_time"))
man["column_map"] = dict(trades=T, markets=M)

# precio YES en centavos (acepta centavos enteros o dolares) y contratos como numero
SCALE = 100 if con.execute(f"SELECT max(CAST({T['yp']} AS DOUBLE)) FROM tr_raw").fetchone()[0] <= 1.0 else 1
man["price_scale"] = SCALE
con.execute(f"""
CREATE TABLE mk AS
SELECT DISTINCT ON (tk) CAST({M['tk']} AS VARCHAR) tk, CAST({M['ev']} AS VARCHAR) ev,
       split_part(CAST({M['ev']} AS VARCHAR), '-', 1) series, lower(CAST({M['res']} AS VARCHAR)) res,
       CAST({M['close']} AS TIMESTAMPTZ) close_ts
FROM mk_raw WHERE lower(CAST({M['res']} AS VARCHAR)) IN ('yes','no')
""")
con.execute(f"""
CREATE TABLE tr AS
WITH b AS (
  SELECT CAST({T['tk']} AS VARCHAR) tk, CAST({T['cnt']} AS DOUBLE) cnt,
         CAST({T['yp']} AS DOUBLE) yp0, lower(CAST({T['side']} AS VARCHAR)) side,
         CAST({T['ts']} AS TIMESTAMPTZ) ts
  FROM tr_raw)
SELECT b.tk, b.cnt, round(b.yp0 * {SCALE}) yp,
       b.side, b.ts, m.ev, m.series, m.res, m.close_ts
FROM b JOIN mk m USING (tk)
WHERE b.cnt > 0 AND b.side IN ('yes','no')
""")
man["n"] = dict(markets_settled=con.execute("SELECT count(*) FROM mk").fetchone()[0],
                trades=con.execute("SELECT count(*) FROM tr").fetchone()[0],
                contracts=con.execute("SELECT sum(cnt) FROM tr").fetchone()[0],
                rango=[str(x) for x in con.execute("SELECT CAST(min(ts) AS VARCHAR), CAST(max(ts) AS VARCHAR) FROM tr").fetchone()])
print(man["n"], round(time.time() - t0), "s", flush=True)

tz = "timezone('America/New_York', ts)" if icu else "(ts - INTERVAL 5 HOUR)"
con.execute(f"""
CREATE TABLE f AS
WITH o AS (
  SELECT *, row_number() OVER (PARTITION BY tk ORDER BY ts) rn,
         coalesce(sum(cnt) OVER (PARTITION BY tk ORDER BY ts ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) vol_prev,
         lag(yp) OVER (PARTITION BY tk ORDER BY ts) yp_prev, ts - INTERVAL 24 HOUR ts24
  FROM tr),
a AS (
  SELECT o.*, h.yp yp_24h FROM o ASOF LEFT JOIN (SELECT tk, ts, yp FROM tr) h
    ON o.tk = h.tk AND o.ts24 >= h.ts)
SELECT ev, series, CAST(timezone('UTC', close_ts) AS DATE) close_date, side,
       CASE WHEN side = 'yes' THEN yp ELSE 100 - yp END p,       -- precio que paga el taker por su lado
       (res = side) taker_win, cnt,
       CASE WHEN epoch(close_ts) - epoch(ts) < 3600 THEN 0 WHEN epoch(close_ts) - epoch(ts) < 6*3600 THEN 1
            WHEN epoch(close_ts) - epoch(ts) < 24*3600 THEN 2 WHEN epoch(close_ts) - epoch(ts) < 72*3600 THEN 3
            WHEN epoch(close_ts) - epoch(ts) < 168*3600 THEN 4 WHEN epoch(close_ts) - epoch(ts) < 720*3600 THEN 5 ELSE 6 END tbin,
       CASE WHEN vol_prev < 1 THEN 0 ELSE least(20, floor(log10(vol_prev) * 3) + 1) END volb,   -- 1/3 de decada
       CASE WHEN cnt < 2 THEN 0 WHEN cnt < 10 THEN 1 WHEN cnt < 100 THEN 2 WHEN cnt < 1000 THEN 3 ELSE 4 END sizeb,
       dayofweek({tz}) dow, floor(hour({tz}) / 4) hour4,
       CASE WHEN yp_prev IS NULL OR yp_24h IS NULL THEN NULL
            WHEN yp_prev - yp_24h <= -10 THEN 0 WHEN yp_prev - yp_24h <= -3 THEN 1 WHEN yp_prev - yp_24h <= 2 THEN 2
            WHEN yp_prev - yp_24h <= 9 THEN 3 ELSE 4 END moveb
FROM a WHERE yp BETWEEN 1 AND 99
""")
print("features", round(time.time() - t0), "s", flush=True)

# sumas por fila: el P&L de cada papel se calcula en local con estas sumas (fees por contrato, ceil, conservador)
SUMS = """count(*) n_trades, sum(cnt) contracts, sum(cnt * p) cost_taker_c, sum(cnt * taker_win::INT) taker_wins,
  sum(cnt * ceil(7 * (p/100.0) * (1 - p/100.0))) taker_fee_c, sum(cnt * ceil(1.75 * (p/100.0) * (1 - p/100.0))) maker_fee_c"""
cubes = {"base_p1c": "p", "tbin": "tbin", "volb": "volb", "sizeb": "sizeb", "dow": "dow", "hour4": "hour4", "moveb": "moveb"}
pb = """CASE WHEN p<5 THEN 0 WHEN p<10 THEN 1 WHEN p<20 THEN 2 WHEN p<30 THEN 3 WHEN p<40 THEN 4 WHEN p<50 THEN 5
  WHEN p<60 THEN 6 WHEN p<70 THEN 7 WHEN p<80 THEN 8 WHEN p<90 THEN 9 WHEN p<95 THEN 10 ELSE 11 END"""
man["cubes"] = {}
for name, x in cubes.items():
    keys = f"series, ev, close_date, side, {'p' if name == 'base_p1c' else pb + ' AS pband, ' + x}"
    path = os.path.join(out, f"cube_{name}.parquet")
    con.execute(f"COPY (SELECT {keys}, {SUMS} FROM f GROUP BY ALL) TO '{path}' (FORMAT parquet, COMPRESSION zstd)")
    man["cubes"][name] = dict(rows=con.execute(f"SELECT count(*) FROM read_parquet('{path}')").fetchone()[0],
                              bytes=os.path.getsize(path))
    print(name, man["cubes"][name], round(time.time() - t0), "s", flush=True)
con.execute(f"COPY (SELECT tk, ev, series, res, close_ts FROM mk) TO '{os.path.join(out, 'markets.parquet')}' (FORMAT parquet, COMPRESSION zstd)")
man["legend"] = dict(
    side="lado del TAKER ('yes'/'no'); p = precio que paga el taker por su lado (c); el maker compra el otro lado a 100 - p",
    pband="0:1-4 1:5-9 2:10-19 3:20-29 4:30-39 5:40-49 6:50-59 7:60-69 8:70-79 9:80-89 10:90-94 11:95-99",
    tbin="0:<1h 1:1-6h 2:6-24h 3:1-3d 4:3-7d 5:7-30d 6:>30d",
    volb="contratos del mercado antes de la operacion: 0 = ninguno; k>=1 = [10^((k-1)/3), 10^(k/3)); cuantiles en local",
    sizeb="0:1 1:2-9 2:10-99 3:100-999 4:>=1000", dow="0=domingo (hora ET)", hour4="tramos de 4 h, hora ET",
    moveb="precio YES de la operacion anterior menos el de la ultima de hace >=24 h: 0:<=-10 1:-9..-3 2:-2..2 3:3..9 4:>=10",
    fees="por contrato, ceil, en c: taker 7p(1-p), maker 1,75p(1-p) (conservador; sin fee maker como sensibilidad)",
    pnl_taker="contracts*100*win - cost_taker_c - taker_fee_c  (win = taker_wins/contracts)",
    pnl_maker="(contracts - taker_wins)*100 - (contracts*100 - cost_taker_c) - maker_fee_c")
man["seconds"] = round(time.time() - t0)
json.dump(man, open(os.path.join(out, "manifest.json"), "w"), indent=1, default=str)
print("hecho", man["seconds"], "s")
