
"""Stage 1: commit-metadata-only clones (--filter=tree:0) of all candidates; extract the default-branch log."""
import subprocess, os, json, sys, time, concurrent.futures as cf, pandas as pd
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # works with PYTHONSAFEPATH=1
from mine_lib import GC
SEP = "\x1f"; FMT = SEP.join(["%H","%P","%an","%ae","%cn","%ce","%at","%ct","%s"])
def work(fn, url, root="repos1", logs="logs1"):
    d = os.path.join(root, fn.replace("/","__")+".git"); out = os.path.join(logs, fn.replace("/","__")+".log")
    if os.path.exists(out): return fn, "cached", 0
    t=time.time()
    if not os.path.exists(os.path.join(d,"HEAD")):
        p = subprocess.run(GC+["clone","-q","--bare","--filter=tree:0","--single-branch","--no-tags",url,d],capture_output=True,text=True,timeout=900)
        if p.returncode: return fn, "clone_fail:"+p.stderr[-200:], time.time()-t
    p = subprocess.run(GC+["-C",d,"log","--format="+FMT,"HEAD"],capture_output=True,timeout=600)
    if p.returncode: return fn, "log_fail", time.time()-t
    open(out,"wb").write(p.stdout); return fn, "ok", time.time()-t
if __name__=="__main__":
    c = pd.read_json("candidates.jsonl", lines=True)
    c = c[c["size"]<=1_000_000]
    os.makedirs("repos1",exist_ok=True); os.makedirs("logs1",exist_ok=True)
    st = open("stage1_status.jsonl","a")
    with cf.ThreadPoolExecutor(int(sys.argv[1]) if len(sys.argv)>1 else 24) as ex:
        futs = [ex.submit(work, r.full_name, r.clone_url) for r in c.itertuples()]
        for i,f in enumerate(cf.as_completed(futs)):
            try: fn,s,t = f.result()
            except Exception as e: fn,s,t = "?", "exc:"+repr(e)[:200], 0
            st.write(json.dumps(dict(full_name=fn,status=s,secs=round(t,1)))+"\n"); st.flush()
    print("DONE")
