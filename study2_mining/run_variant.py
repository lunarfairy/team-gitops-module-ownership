"""Run analyse_repo for one analysis variant over a list of repositories (one worker process).
usage: python run_variant.py <names.txt> <variant> <out.jsonl> [--workdir DIR] [--candidates FILE]
Run from any directory: analyze/mine_lib are imported from this script's folder; --workdir (default: current
directory) must contain the logs1/, data2/, repos2/ (and numstat/ for the lines variants) folders written by
stage1/stage2 or by reproduce.py; --candidates defaults to candidates.jsonl next to this script.
variants: main | nomerge | drop10 | lines | commits_sub (commit weighting on the lines subsample)"""
import sys, os, json, traceback
import pandas as pd
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import analyze
WD = "."

def load(fn):
    k = fn.replace("/", "__")
    meta = open(os.path.join(WD, "logs1", k + ".log"), "rb").read()
    files = open(os.path.join(WD, "data2", k, "files_log.txt"), "rb").read()
    hf = open(os.path.join(WD, "data2", k, "head_files.txt"), encoding="utf-8", errors="replace").read().splitlines()
    hf = [h.strip('"') for h in hf]
    return meta, files, hf, os.path.join(WD, "repos2", k)

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(); ap.add_argument("names"); ap.add_argument("variant"); ap.add_argument("out")
    ap.add_argument("--workdir", default="."); ap.add_argument("--candidates", default=os.path.join(HERE, "candidates.jsonl"))
    a = ap.parse_args(); WD = a.workdir
    names = [l.strip() for l in open(a.names) if l.strip()]
    var = a.variant; out = open(a.out, "w", encoding="utf-8")
    cand = pd.read_json(a.candidates, lines=True).set_index("full_name")
    for fn in names:
        try:
            meta, files, hf, wt = load(fn)
            info = dict(full_name=fn, description=cand.loc[fn, "description"] if fn in cand.index else "")
            kw = dict(merge_ids=True, weight="commits", drop_first_frac=0.0, full_outputs=True)
            if var == "nomerge": kw["merge_ids"] = False
            if var == "drop10": kw["drop_first_frac"] = 0.10
            if var in ("lines", "commits_sub"):
                ns = analyze.parse_numstat(open(os.path.join(WD, "numstat", fn.replace("/", "__") + ".txt"), "rb").read())
                kw["numstat"] = ns
                if var == "lines": kw["weight"] = "lines"
            R, M, P = analyze.analyse_repo(meta, files, hf, wt, info, **kw)
            st, flags = analyze.classify_stratum(info, M)
            R["stratum"] = st; R.update(flags); R["variant"] = var
            out.write(json.dumps(dict(repo=R, modules=M if var == "main" else
                                      [{k: m[k] for k in ("module", "n_commits", "top_share", "kind", "n_contributors")} for m in M],
                                      pairs=P if var == "main" else None), default=str) + "\n")
        except Exception as e:
            out.write(json.dumps(dict(repo=dict(full_name=fn, variant=var, error=traceback.format_exc()[-800:]))) + "\n")
        out.flush()
