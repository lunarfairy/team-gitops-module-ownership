
"""Harvest candidate Terraform repositories from the GitHub search API (unauthenticated).
Query template: language:HCL fork:false archived:false pushed:>=2024-01-01 stars:<lo>..<hi> [created:<a>..<b>]
Strata by stars; a stratum whose total_count exceeds 1000 is split recursively by creation date.
Sleeps keep the rate at <= 9 requests per minute."""
import requests, time, json, datetime as dt, sys
BASE = "language:HCL fork:false archived:false pushed:>=2024-01-01"
STAR_STRATA = [(10,19),(20,49),(50,99),(100,249),(250,999),(1000,1000000)]
OUT = sys.argv[1] if len(sys.argv)>1 else "candidates.jsonl"
LOG = OUT.replace(".jsonl","_queries.json")
S = requests.Session(); S.headers["Accept"]="application/vnd.github+json"
last=[0.0]
def get(q, page):
    while True:
        wait = 6.7 - (time.time()-last[0])
        if wait>0: time.sleep(wait)
        last[0]=time.time()
        r = S.get("https://api.github.com/search/repositories", params=dict(q=q, sort="stars", order="desc", per_page=100, page=page), timeout=60)
        if r.status_code==200: return r.json()
        print("HTTP", r.status_code, r.text[:200], flush=True)
        time.sleep(65)
queries=[]; seen=set(); fo=open(OUT,"w",encoding="utf-8")
def run(q):
    j = get(q,1); tc=j["total_count"]
    return tc, j
def harvest(q, tc, first):
    n=0; pages = min(10, (tc+99)//100)
    for p in range(1, pages+1):
        j = first if p==1 else get(q,p)
        for it in j["items"]:
            n+=1
            if it["full_name"] in seen: continue
            seen.add(it["full_name"])
            fo.write(json.dumps({k:it.get(k) for k in ["full_name","stargazers_count","forks_count","size","created_at","pushed_at","default_branch","fork","archived","language","description","clone_url"]} | {"topics":it.get("topics",[]),"query":q})+"\n")
        fo.flush()
        if len(j["items"])<100: break
    return n
def split(lo, hi, a, b):
    q = f"{BASE} stars:{lo}..{hi} created:{a.isoformat()}..{b.isoformat()}"
    tc, j = run(q)
    if tc>1000 and (b-a).days>30:
        mid = a + (b-a)/2
        split(lo,hi,a,mid); split(lo,hi,mid+dt.timedelta(days=1),b); return
    n = harvest(q, tc, j); queries.append(dict(q=q,total_count=tc,retrieved=n)); print(q, tc, n, len(seen), flush=True)
for lo,hi in STAR_STRATA:
    split(lo,hi, dt.date(2008,1,1), dt.date(2026,11,4))
json.dump(dict(drawn_utc=dt.datetime.utcnow().isoformat()+"Z", base=BASE, star_strata=STAR_STRATA, queries=queries, n_unique=len(seen)), open(LOG,"w"), indent=1)
print("DONE", len(seen))
