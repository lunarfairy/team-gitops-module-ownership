"""3-repository smoke test of the archive's reproduce mode.
usage: python smoke_test.py [--workdir smoke] [--results data/results_main.jsonl]
Clones three small integrated repositories at their pinned SHAs (reproduce.py), re-runs the main analysis
(run_variant.py), runs analyze_ext.py with 50 permutations, and checks the per-repository fields against the
archived results_main.jsonl. Exit code 0 = all fields identical."""
import os, sys, json, csv, subprocess, argparse
HERE = os.path.dirname(os.path.abspath(__file__))
SMOKE = ["DevopsArtFactory/aws-provisioning", "Eraszz/blog-projects", "collabnix/terraform"]
FIELDS = ["n_nonmerge_human", "n_humans", "n_modules", "n_modules_active5", "median_module_top_share", "share_modules_owner_ge50",
          "cross_module_commit_share", "cross_module_pr_share", "stc", "squash_share", "has_codeowners", "top4_share_1", "stratum"]
ap = argparse.ArgumentParser(); ap.add_argument("--workdir", default="smoke")
ap.add_argument("--results", default=os.path.join(HERE, "data", "results_main.jsonl")); a = ap.parse_args()
os.makedirs(a.workdir, exist_ok=True); wd = os.path.abspath(a.workdir)
open(os.path.join(wd, "names.txt"), "w").write("\n".join(SMOKE))
py = sys.executable
subprocess.run([py, os.path.join(HERE, "reproduce.py"), "--list", os.path.join(HERE, "repo_list_head_shas.csv"), "--names", "names.txt",
                "--threads", "3", "--workdir", "."], cwd=wd, check=True)
subprocess.run([py, os.path.join(HERE, "run_variant.py"), "names.txt", "main", "smoke_main.jsonl", "--workdir", "."], cwd=wd, check=True)
subprocess.run([py, os.path.join(HERE, "analyze_ext.py"), "names.txt", "smoke_ext", "--perm", "50"], cwd=wd, check=True)
orig = {}
for l in open(a.results, encoding="utf-8"):
    r = json.loads(l)["repo"]
    if r["full_name"] in SMOKE: orig[r["full_name"]] = r
bad = 0
for l in open(os.path.join(wd, "smoke_main.jsonl"), encoding="utf-8"):
    r = json.loads(l)["repo"]; o = orig[r["full_name"]]
    for f in FIELDS:
        x, y = r.get(f), o.get(f)
        same = x == y or (isinstance(x, float) and isinstance(y, float) and (abs(x - y) < 1e-9 or (x != x and y != y)))
        if not same: bad += 1; print("DIFF", r["full_name"], f, x, y)
    print("checked", r["full_name"])
print("SMOKE TEST", "PASSED" if bad == 0 else f"FAILED ({bad} differences)"); sys.exit(1 if bad else 0)
