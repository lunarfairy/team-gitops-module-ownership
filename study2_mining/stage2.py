"""Stage 2: for repos passing the stage-1 history filters, make a blob-less partial clone
(--filter=blob:none), sparse-checkout only Terraform sources and CODEOWNERS at HEAD, and export
(i) the HEAD file list, (ii) per-commit touched paths for every non-merge commit (tree diffs only,
rename detection off so no historical blobs are fetched), (iii) the HEAD SHA."""
import subprocess, os, sys, json, time, concurrent.futures as cf
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # works with PYTHONSAFEPATH=1
from mine_lib import GC

PATTERNS = ["*.tf", "*.tf.json", "CODEOWNERS", "terragrunt.hcl", "*.hcl"]

def run(args, **kw):
    return subprocess.run(GC + args, capture_output=True, **kw)

def work(fn, root="repos2", out="data2"):
    key = fn.replace("/", "__")
    d = os.path.join(root, key); o = os.path.join(out, key)
    if os.path.exists(os.path.join(o, "done")): return fn, "cached", 0
    os.makedirs(o, exist_ok=True); t = time.time()
    if not os.path.exists(os.path.join(d, ".git", "HEAD")):
        p = run(["clone", "-q", "--filter=blob:none", "--no-checkout", "--single-branch", "--no-tags",
                 f"https://github.com/{fn}.git", d], timeout=1800)
        if p.returncode: return fn, "clone_fail:" + p.stderr.decode(errors="replace")[-200:], time.time() - t
    head = run(["-C", d, "rev-parse", "HEAD"]).stdout.decode().strip()
    files = run(["-C", d, "ls-tree", "-r", "--name-only", "HEAD"]).stdout
    open(os.path.join(o, "head_files.txt"), "wb").write(files)
    lg = run(["-C", d, "log", "--no-merges", "--no-renames", "--name-only", "--format=@@%H", "HEAD"], timeout=1800)
    if lg.returncode: return fn, "log_fail", time.time() - t
    open(os.path.join(o, "files_log.txt"), "wb").write(lg.stdout)
    run(["-C", d, "sparse-checkout", "set", "--no-cone"] + PATTERNS, timeout=1800)
    p = run(["-C", d, "checkout", "-q", "HEAD"], timeout=1800)
    json.dump(dict(full_name=fn, head=head, checkout_rc=p.returncode,
                   checkout_err=p.stderr.decode(errors="replace")[-200:]), open(os.path.join(o, "meta.json"), "w"))
    open(os.path.join(o, "done"), "w").write("1")
    return fn, "ok", time.time() - t

if __name__ == "__main__":
    names = [l.strip() for l in open(sys.argv[1]) if l.strip()]
    nthr = int(sys.argv[2]) if len(sys.argv) > 2 else 16
    os.makedirs("repos2", exist_ok=True); os.makedirs("data2", exist_ok=True)
    st = open("stage2_status.jsonl", "a")
    with cf.ThreadPoolExecutor(nthr) as ex:
        futs = {ex.submit(work, n): n for n in names}
        for f in cf.as_completed(futs):
            try: fn, s, t = f.result()
            except Exception as e: fn, s, t = futs[f], "exc:" + repr(e)[:200], 0
            st.write(json.dumps(dict(full_name=fn, status=s, secs=round(t, 1))) + "\n"); st.flush()
    print("DONE")
