"""Validate message-based PR detection against GitHub's merged-PR records (unauthenticated search API).
usage: python pr_validate.py <names.txt> <out.jsonl> [--workdir .] [--candidates candidates.jsonl]
Detected PRs: mainline (first-parent) commits whose subject starts 'Merge pull request #N' (merge) or ends '(#N)'
(squash), as in analyze.delivery_units, any author. Reference: search/issues with
'repo:R is:pr is:merged base:<default branch> merged:<=<committer time of the pinned SHA>'; up to 3 pages of 100.
Number-level precision/recall is computed when the reference list is complete (total_count <= 300)."""
import os, sys, json, time, re, argparse, requests, pandas as pd, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze
from mine_lib import parse_meta_log, PR_MERGE, SQUASH

def detected(fn, wd):
    cs = parse_meta_log(open(os.path.join(wd, "logs1", fn.replace("/", "__") + ".log"), "rb").read())
    nums = {}
    by = {c["h"]: c for c in cs}
    for m, kind, intro in analyze.delivery_units(cs):
        s = by[m]["s"]
        if kind == "pr_merge": nums[int(PR_MERGE.match(s).group(1))] = "merge"
        elif kind == "squash_pr": nums[int(SQUASH.search(s).group(1))] = "squash"
    return nums, cs[0]["ct"]

def get(q, page):
    for attempt in range(6):
        r = requests.get("https://api.github.com/search/issues", params=dict(q=q, per_page=100, page=page), timeout=60)
        if r.status_code == 200: return r.json()
        time.sleep(40)
    return None

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("names"); ap.add_argument("out")
    ap.add_argument("--workdir", default="."); ap.add_argument("--candidates", default="candidates.jsonl")
    a = ap.parse_args()
    cand = pd.read_json(a.candidates, lines=True).set_index("full_name")
    out = open(a.out, "a", encoding="utf-8")
    for fn in [l.strip() for l in open(a.names) if l.strip()]:
        det, ct = detected(fn, a.workdir)
        ts = dt.datetime.fromtimestamp(ct, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        q = f"repo:{fn} is:pr is:merged base:{cand.loc[fn, 'default_branch']} merged:<={ts}"
        js = get(q, 1); time.sleep(6.5)
        if js is None: out.write(json.dumps(dict(full_name=fn, error="api")) + "\n"); continue
        tot = js["total_count"]; items = js["items"]; page = 1
        while tot <= 300 and len(items) < tot and page < 3:
            page += 1; j2 = get(q, page); time.sleep(6.5)
            if not j2: break
            items += j2["items"]
        ref = sorted({it["number"] for it in items})
        complete = len(ref) == tot
        rec = dict(full_name=fn, head_time=ts, n_detected=len(det), n_detected_merge=sum(v == "merge" for v in det.values()),
                   n_detected_squash=sum(v == "squash" for v in det.values()), api_total=tot, api_complete=complete)
        if complete:
            inter = set(det) & set(ref)
            rec.update(n_both=len(inter), n_detected_not_api=len(set(det) - set(ref)), n_api_not_detected=len(set(ref) - set(det)),
                       detected_not_api=sorted(set(det) - set(ref))[:50], api_not_detected=sorted(set(ref) - set(det))[:50])
        out.write(json.dumps(rec) + "\n"); out.flush()
    print("DONE")
