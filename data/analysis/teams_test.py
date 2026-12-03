import requests,time,datetime as dt,collections
from concurrent.futures import ThreadPoolExecutor
import sys as _s, os as _o; _s.path.insert(0, _o.path.dirname(_o.path.dirname(_o.path.dirname(_o.path.abspath(__file__))))); import endpoints
B=endpoints.EXTERNAL + "/trade-api/v2"
S=requests.Session()
def get(path,params):
    for i in range(6):
        try: r=S.get(B+path,params=params,timeout=30)
        except Exception: time.sleep(2+i); continue
        if r.status_code==429: time.sleep(1+i); continue
        return r.json() if r.status_code==200 else {}
    return {}
def paged(path,params):
    out=[];c=None
    while True:
        p=dict(params,limit=1000)
        if c:p['cursor']=c
        d=get(path,p); out+=d.get('markets',[]); c=d.get('cursor')
        if not c: return out
ms={}
for s in ("KXLALIGAGAME","KXUCLGAME","KXEPLGAME","KXSERIEAGAME","KXBUNDESLIGAGAME"):
    for m in paged("/markets",{"series_ticker":s,"status":"settled"})+paged("/historical/markets",{"series_ticker":s}):
        if m.get('result') in ('yes','no') and not m['ticker'].endswith('-TIE'): ms[m['ticker']]=m
print(len(ms),"team-win markets")
def price(m):
    t=m['ticker'];s=t.split('-')[0];end=int(dt.datetime.fromisoformat(m['close_time'].replace('Z','+00:00')).timestamp())
    for path in (f"/series/{s}/markets/{t}/candlesticks",f"/historical/markets/{t}/candlesticks"):
        cs=get(path,{"start_ts":end-86400*2,"end_ts":end-3*3600,"period_interval":60}).get('candlesticks',[])
        cs=[c for c in cs if (c.get('yes_ask') or {}).get('close') not in (None,'') or (c.get('yes_ask') or {}).get('close_dollars')]
        if cs:
            a=cs[-1]['yes_ask'];v=float(a.get('close_dollars') or a['close']);v=v/100 if v>1.5 else v
            if 0.02<v<0.98: return (t,v,m['result'])
    return None
with ThreadPoolExecutor(6) as ex: rows=[r for r in ex.map(price,ms.values()) if r]
def roi(b): c=sum(r[1] for r in b); return f"{len(b)} picks, won {sum(r[2]=='yes' for r in b)/len(b):.0%}, profit per $1 {(sum(r[2]=='yes' for r in b)-c)/c:+.1%}" if b else "-"
import io,os
buf=io.StringIO()
_print=print
def print(*a,**k):
    _print(*a,**k); _print(*a,**k,file=buf)
print("ALL teams, always back:",roi(rows))
for lo,hi in ((0,.2),(.2,.4),(.4,.6),(.6,.75),(.75,.85),(.85,.98)): print(f"price {lo}-{hi}:",roi([r for r in rows if lo<=r[1]<hi]))
team=collections.defaultdict(list)
for r in rows: team[r[0].rsplit('-',1)[1]].append(r)
best=sorted(((sum(x[2]=='yes' for x in b)-sum(x[1] for x in b))/sum(x[1] for x in b),k,len(b)) for k,b in team.items() if len(b)>=20)
print("teams with 20+ games, worst 5:",[(k,n,f"{v:+.0%}") for v,k,n in best[:5]]); print("best 5:",[(k,n,f"{v:+.0%}") for v,k,n in best[-5:]])
# split in time halves: does last half's best team stay best?


# both halves by date: does backing favorites hold over time?
rows.sort(key=lambda r: r[0].split('-')[1])
h=len(rows)//2
for lo,hi in ((.6,.75),(.75,.85),(.85,.98)):
    print(f"price {lo}-{hi} first half:",roi([r for r in rows[:h] if lo<=r[1]<hi]),"| second half:",roi([r for r in rows[h:] if lo<=r[1]<hi]))
bar=[r for r in rows if r[0].endswith('-BAR')]
print("Barcelona:",roi(bar))
open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),"world_analysis.md"),"w").write("# Backing football teams on Kapp (buy YES win, pay the ask 3h before close)\n\n```\n"+buf.getvalue()+"```\n")
