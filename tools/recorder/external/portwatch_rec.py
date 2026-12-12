r"""K-STRAITS paso 0 (tester 3). Captura de IMF PortWatch (ArcGIS, solo lectura publica, sin clave) de Ormuz, Suez y Bab el-Mandeb.
Cada ejecucion: guarda el JSON bruto con la hora UTC (inmutable), la ultima edicion de la capa y actualiza latido.txt.
Modos: (sin args) captura | check (watchdog: escribe ALARMA.txt si latido > 13 h; la borra si vuelve). Solo stdlib.
Lector: Kalshi tester 3 (estado/kalshi-tester-3.md) y el Jefe de pruebas; alarma = D:\Research\kalshi\data\raw\portwatch\ALARMA.txt"""
import sys, os, json, time, datetime as dt, urllib.request, urllib.parse
OUT = 'D:/Research/kalshi/data/raw/portwatch'; B = 'https://services9.arcgis.com/weJ1QsnbMYJlCHdG/ArcGIS/rest/services/Daily_Chokepoints_Data/FeatureServer/0'
NAMES = ['Strait of Hormuz', 'Suez Canal', 'Bab el-Mandeb Strait']; MAXH = 13
def now(): return dt.datetime.now(dt.timezone.utc)
def get(url, q):
    u = url + '?' + urllib.parse.urlencode(q)
    for i in range(3):
        try: return json.load(urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'research-client'}), timeout=60))
        except Exception as e: err = e; time.sleep(5 * (i + 1))
    raise err
def write_alarm(msg):
    open(OUT + '/ALARMA.txt', 'w').write(now().strftime('%Y-%m-%dT%H:%MZ') + ' ' + msg + '\n')
def latido_age():
    try: return (now() - dt.datetime.fromisoformat(open(OUT + '/latido.txt').read().split()[0])).total_seconds() / 3600
    except Exception: return 999
if len(sys.argv) > 1 and sys.argv[1] == 'check':
    a = latido_age()
    if a > MAXH: write_alarm(f'ALARMA: ultima captura hace {a:.1f} h (>{MAXH} h = 2 capturas saltadas)')
    elif os.path.exists(OUT + '/ALARMA.txt'): os.replace(OUT + '/ALARMA.txt', OUT + '/ALARMA_resuelta_' + now().strftime('%Y%m%dT%H%MZ') + '.txt')
    sys.exit(0)
try:
    since = (now() - dt.timedelta(days=45)).strftime('%Y-%m-%d')
    where = "portname IN (" + ','.join("'%s'" % n for n in NAMES) + ") AND date >= timestamp '%s 00:00:00'" % since
    d = get(B + '/query', dict(where=where, outFields='date,portname,n_total,n_tanker,n_cargo,capacity', orderByFields='portname,date', returnGeometry='false', f='json', resultRecordCount=2000))
    meta = get(B, dict(f='json')); ed = meta.get('editingInfo', {})
    feats = [x['attributes'] for x in d['features']]; assert len(feats) > 30, 'pocas filas'
    t = now(); f = OUT + '/' + t.strftime('%Y%m%dT%H%MZ') + '.json'
    json.dump(dict(captured_utc=t.isoformat(), editingInfo=ed, n=len(feats), rows=feats), open(f, 'w'))
    open(OUT + '/latido.txt', 'w').write(t.isoformat() + ' ok ' + str(len(feats)) + ' filas\n')
except Exception as e:
    open(OUT + '/errores.log', 'a').write(now().isoformat() + ' ' + repr(e) + '\n'); sys.exit(1)
