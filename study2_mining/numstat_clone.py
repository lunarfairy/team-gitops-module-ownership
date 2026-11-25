"""Lines-changed robustness subsample: full (blob-inclusive) bare clone of the default branch and
`git log --no-merges --no-renames --numstat` (added+deleted lines per file per commit) at the pinned SHA.
usage: python numstat_clone.py <names.txt> [threads] [--shas repo_list_head_shas.csv]"""
import subprocess, os, sys, csv, json, time, concurrent.futures as cf
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # works with PYTHONSAFEPATH=1
from mine_lib import GC

def work(fn, sha="HEAD"):
    k = fn.replace("/", "__"); d = os.path.join("repos3", k + ".git"); o = os.path.join("numstat", k + ".txt")
    if os.path.exists(o): return fn, "cached", 0
    t = time.time()
    if not os.path.exists(os.path.join(d, "HEAD")):
        p = subprocess.run(GC + ["clone", "-q", "--bare", "--single-branch", "--no-tags", f"https://github.com/{fn}.git", d],
                           capture_output=True, timeout=3600)
        if p.returncode: return fn, "clone_fail:" + p.stderr.decode(errors="replace")[-200:], time.time() - t
    if sha != "HEAD" and subprocess.run(GC + ["-C", d, "cat-file", "-e", sha + "^{commit}"], capture_output=True).returncode:
        subprocess.run(GC + ["-C", d, "fetch", "-q", "origin", sha], capture_output=True, timeout=3600)
    p = subprocess.run(GC + ["-C", d, "log", "--no-merges", "--no-renames", "--numstat", "--format=@@%H", sha],
                       capture_output=True, timeout=3600)
    if p.returncode: return fn, "log_fail", time.time() - t
    open(o + ".tmp", "wb").write(p.stdout); os.replace(o + ".tmp", o)
    return fn, "ok", time.time() - t

if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    shas = {}
    if "--shas" in sys.argv:
        shas = {r["full_name"]: r["head_sha"] for r in csv.DictReader(open(sys.argv[sys.argv.index("--shas") + 1], encoding="utf-8"))}
        args = [a for a in args if a != sys.argv[sys.argv.index("--shas") + 1]]
    names = [l.strip() for l in open(args[0]) if l.strip()]
    os.makedirs("repos3", exist_ok=True); os.makedirs("numstat", exist_ok=True)
    st = open("numstat_status.jsonl", "a")
    with cf.ThreadPoolExecutor(int(args[1]) if len(args) > 1 else 12) as ex:
        futs = {ex.submit(work, n, shas.get(n, "HEAD")): n for n in names}
        for f in cf.as_completed(futs):
            try: fn, s, t = f.result()
            except Exception as e: fn, s, t = futs[f], "exc:" + repr(e)[:200], 0
            st.write(json.dumps(dict(full_name=fn, status=s, secs=round(t, 1))) + "\n"); st.flush()
    print("DONE")
