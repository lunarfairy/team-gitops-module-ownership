"""Reproduce mode: rebuild the Study 2 inputs from the archived repository list at the pinned HEAD SHAs.
usage: python reproduce.py [--list repo_list_head_shas.csv] [--strata integrated,...] [--included-only]
                           [--names names.txt] [--threads 16] [--workdir .]
For every repository it (1) makes a blob-less partial clone of the default branch
(git -c http.sslBackend=openssl clone --filter=blob:none --no-checkout --single-branch --no-tags),
(2) fetches the pinned SHA if it is no longer reachable from the default branch, and then writes, AT THE PINNED SHA,
the same files the original pipeline produced:
  logs1/<owner>__<repo>.log            commit metadata (%H %P %an %ae %cn %ce %at %ct %s, \x1f-separated)
  data2/<key>/head_files.txt           git ls-tree -r --name-only <sha>
  data2/<key>/files_log.txt            git log --no-merges --no-renames --name-only --format=@@%H <sha>
  data2/<key>/meta.json, done
  repos2/<key>/                        sparse checkout (*.tf, *.tf.json, *.hcl, CODEOWNERS, README*) of <sha>
so that run_variant.py can be run unchanged afterwards. Only historical trees are downloaded, plus the blobs of
the checked-out HEAD files."""
import argparse, csv, json, os, subprocess, sys, time, concurrent.futures as cf
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # works with PYTHONSAFEPATH=1
from mine_lib import GC, SEP

FMT = SEP.join(["%H", "%P", "%an", "%ae", "%cn", "%ce", "%at", "%ct", "%s"])
PATTERNS = ["*.tf", "*.tf.json", "CODEOWNERS", "terragrunt.hcl", "*.hcl", "/README*", "/readme*"]

def run(args, **kw):
    return subprocess.run(GC + args, capture_output=True, **kw)

def work(fn, sha, wd):
    key = fn.replace("/", "__")
    d = os.path.join(wd, "repos2", key); o = os.path.join(wd, "data2", key)
    if os.path.exists(os.path.join(o, "done")): return fn, "cached", 0
    os.makedirs(o, exist_ok=True); t = time.time()
    if not os.path.exists(os.path.join(d, ".git", "HEAD")):
        p = run(["clone", "-q", "--filter=blob:none", "--no-checkout", "--single-branch", "--no-tags",
                 f"https://github.com/{fn}.git", d], timeout=3600)
        if p.returncode: return fn, "clone_fail:" + p.stderr.decode(errors="replace")[-200:], time.time() - t
    if run(["-C", d, "cat-file", "-e", sha + "^{commit}"]).returncode:
        p = run(["-C", d, "fetch", "-q", "--filter=blob:none", "origin", sha], timeout=3600)
        if p.returncode: return fn, "sha_unavailable", time.time() - t
    lg = run(["-C", d, "log", "--format=" + FMT, sha], timeout=3600)
    if lg.returncode: return fn, "log_fail", time.time() - t
    os.makedirs(os.path.join(wd, "logs1"), exist_ok=True)
    open(os.path.join(wd, "logs1", key + ".log"), "wb").write(lg.stdout)
    open(os.path.join(o, "head_files.txt"), "wb").write(run(["-C", d, "ls-tree", "-r", "--name-only", sha]).stdout)
    fl = run(["-C", d, "log", "--no-merges", "--no-renames", "--name-only", "--format=@@%H", sha], timeout=3600)
    if fl.returncode: return fn, "files_log_fail", time.time() - t
    open(os.path.join(o, "files_log.txt"), "wb").write(fl.stdout)
    run(["-C", d, "sparse-checkout", "set", "--no-cone"] + PATTERNS, timeout=3600)
    p = run(["-C", d, "checkout", "-q", "--detach", sha], timeout=3600)
    json.dump(dict(full_name=fn, head=sha, checkout_rc=p.returncode,
                   checkout_err=p.stderr.decode(errors="replace")[-200:]), open(os.path.join(o, "meta.json"), "w"))
    open(os.path.join(o, "done"), "w").write("1")
    return fn, "ok", time.time() - t

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", default="repo_list_head_shas.csv")
    ap.add_argument("--strata", default="")
    ap.add_argument("--included-only", action="store_true")
    ap.add_argument("--names", default="")
    ap.add_argument("--threads", type=int, default=16)
    ap.add_argument("--workdir", default=".")
    a = ap.parse_args()
    rows = list(csv.DictReader(open(a.list, encoding="utf-8")))
    if a.included_only: rows = [r for r in rows if r["included"] == "True"]
    if a.strata: rows = [r for r in rows if r["stratum"] in a.strata.split(",")]
    if a.names:
        keep = {l.strip() for l in open(a.names) if l.strip()}; rows = [r for r in rows if r["full_name"] in keep]
    for sub in ("repos2", "data2", "logs1"): os.makedirs(os.path.join(a.workdir, sub), exist_ok=True)
    st = open(os.path.join(a.workdir, "reproduce_status.jsonl"), "a")
    with cf.ThreadPoolExecutor(a.threads) as ex:
        futs = {ex.submit(work, r["full_name"], r["head_sha"], a.workdir): r["full_name"] for r in rows}
        for f in cf.as_completed(futs):
            try: fn, s, t = f.result()
            except Exception as e: fn, s, t = futs[f], "exc:" + repr(e)[:200], 0
            st.write(json.dumps(dict(full_name=fn, status=s, secs=round(t, 1))) + "\n"); st.flush()
    print("DONE", len(rows))
