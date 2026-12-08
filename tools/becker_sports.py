"""P5 K-SPORTS-RO (registro kalshi-2026-12-07-sports-ro.md + adenda v1.1): extraccion bruta de los trades
de Becker de las series de ganador del partido KXMLBGAME y KXNFLGAME, y de sus filas de markets.

Corre en GitHub Actions (becker.yml), sin secrets ni commits. Solo copia filas tal cual (sin calcular nada
sobre precios ni resultados): el analisis se hace despues en local con un scorer cuyo hash va al LOG antes
de leer estos trades. El manifiesto solo lleva recuentos y rangos de fechas (metadatos).

  python tools/becker_sports.py <dir_con_data_kalshi> <out_dir>
"""
import glob, hashlib, json, os, platform, sys, time

import duckdb

SERIES = ("KXMLBGAME", "KXNFLGAME")

src, out = sys.argv[1], sys.argv[2]
os.makedirs(out, exist_ok=True)
t0 = time.time()
man = dict(task="P5 K-SPORTS-RO extraccion Becker (adenda v1.1)", result_type="BACKTEST (dataset historico publico)",
           src=src, series=SERIES, python=platform.python_version(), duckdb=duckdb.__version__,
           code_sha256=hashlib.sha256(open(__file__, "rb").read()).hexdigest())


def find(kind):
    pats = [os.path.join(src, "**", f"{kind}*", "**", "*.parquet"), os.path.join(src, "**", f"*{kind}*.parquet")]
    return sorted({f for p in pats for f in glob.glob(p, recursive=True)})


tr_files, mk_files = find("trades"), find("markets")
man["files"] = dict(trades=len(tr_files), markets=len(mk_files))
if not tr_files or not mk_files:
    sys.exit("no encuentro parquet de trades o markets")

tmp = os.environ.get("DUCK_TMP", os.path.join(out, "..", "ducktmp"))
os.makedirs(tmp, exist_ok=True)
con = duckdb.connect(os.path.join(tmp, "sports.duckdb"))
con.execute(f"SET temp_directory='{tmp}'; SET memory_limit='{os.environ.get('DUCK_MEM', '11GB')}'")
try:
    con.execute("SET TimeZone='UTC'")
except Exception:
    pass
con.execute(f"CREATE OR REPLACE VIEW tr_raw AS SELECT * FROM read_parquet({tr_files!r}, union_by_name=true)")
con.execute(f"CREATE OR REPLACE VIEW mk_raw AS SELECT * FROM read_parquet({mk_files!r}, union_by_name=true)")
man["schema"] = dict(trades=con.execute("DESCRIBE tr_raw").fetchall(), markets=con.execute("DESCRIBE mk_raw").fetchall())

like = " OR ".join(f"ticker LIKE '{s}-%'" for s in SERIES)
con.execute(f"COPY (SELECT * FROM tr_raw WHERE {like} ORDER BY ticker, created_time, trade_id) "
            f"TO '{out}/sports_trades.parquet' (FORMAT parquet, COMPRESSION zstd)")
con.execute(f"COPY (SELECT * FROM mk_raw WHERE {like} ORDER BY ticker) "
            f"TO '{out}/sports_markets.parquet' (FORMAT parquet, COMPRESSION zstd)")

# solo metadatos: recuentos y rango de fechas por serie (nada de precios ni resultados)
q = lambda f: con.execute(
    f"SELECT split_part(ticker, '-', 1) s, count(*), count(DISTINCT trade_id), min(created_time)::VARCHAR, "
    f"max(created_time)::VARCHAR FROM read_parquet('{out}/{f}') GROUP BY 1 ORDER BY 1").fetchall()
man["trades_por_serie"] = q("sports_trades.parquet")
man["markets_por_serie"] = con.execute(
    f"SELECT split_part(ticker, '-', 1), count(*), count(DISTINCT ticker) FROM read_parquet('{out}/sports_markets.parquet') "
    f"GROUP BY 1 ORDER BY 1").fetchall()
for f in ("sports_trades.parquet", "sports_markets.parquet"):
    man.setdefault("artifacts", {})[f] = dict(bytes=os.path.getsize(f"{out}/{f}"),
                                              sha256=hashlib.sha256(open(f"{out}/{f}", "rb").read()).hexdigest())
man["seconds"] = round(time.time() - t0)
json.dump(man, open(f"{out}/manifest_sports.json", "w"), indent=1, default=str)
print(json.dumps({k: man[k] for k in ("trades_por_serie", "markets_por_serie", "artifacts", "seconds")}, default=str))
