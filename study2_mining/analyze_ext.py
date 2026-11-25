"""Revision extensions for Study 2 (run after reproduce.py; same layout as run_variant.py).
usage: python analyze_ext.py <names.txt> <out_prefix> [--perm 1000] [--workdir .]
Per repository it rebuilds exactly the commit/module structures of analyze.analyse_repo (main variant) and writes
  <out_prefix>_commits.csv.gz  one row per module-touching non-merge human commit: repo, commit index, anonymised
                               identity id (id0, id1, ... from build_identities; no names or e-mails), committer time,
                               author time, '|'-joined module set
  <out_prefix>_stc.jsonl       socio-technical congruence: observed (identical to analyze.py), a permutation null
                               (developer labels permuted among the commits of each 90-day window, which preserves
                               every developer's commit count in that window), and two dependency-timing variants
                               that use only co-change dependencies (support >= 2) observed in EARLIER windows,
                               without / with the HEAD structural references."""
import os, sys, json, gzip, csv, itertools, collections, argparse
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze
from mine_lib import parse_meta_log, build_identities, is_bot, module_dirs_from_tree, make_file2mod

def prep(fn, wd):
    k = fn.replace("/", "__")
    meta = open(os.path.join(wd, "logs1", k + ".log"), "rb").read()
    files = analyze.parse_files_log(open(os.path.join(wd, "data2", k, "files_log.txt"), "rb").read())
    hf = [h.strip('"') for h in open(os.path.join(wd, "data2", k, "head_files.txt"), encoding="utf-8", errors="replace").read().splitlines()]
    wt = os.path.join(wd, "repos2", k)
    commits = parse_meta_log(meta)
    pairs = {(c["an"], c["ae"]) for c in commits}
    ids = build_identities(pairs, merge=True); bot = {p: is_bot(*p) for p in pairs}
    nm = [c for c in commits if len(c["parents"]) <= 1 and not bot[(c["an"], c["ae"])]]
    for c in nm: c["id"] = ids[(c["an"], c["ae"])]
    nm.sort(key=lambda c: (c["ct"], c["at"]))
    mods = module_dirs_from_tree(hf); f2m = make_file2mod(mods)
    cm = {}; cf = {}
    for c in nm:
        fl = files.get(c["h"], [])
        cm[c["h"]] = {m for m in (f2m(p) for p in fl) if m is not None}
        cf[c["h"]] = {p for p in fl if f2m(p) is not None}
    touching = [c for c in nm if cm[c["h"]]]
    edges = set()
    for m in mods:
        p = analyze.parse_module_dir(os.path.join(wt, m) if m != "." else wt)
        for s in p["local_sources"]:
            t = os.path.normpath(os.path.join(m if m != "." else "", s)).replace("\\", "/")
            if t in mods and t != m: edges.add(tuple(sorted((m, t))))
    pair_sup = collections.Counter(); msup = collections.Counter()
    for c in touching:
        s = cm[c["h"]]
        if len(s) > analyze.MAX_MODS_COCHANGE: continue
        for m in s: msup[m] += 1
        for a, b in itertools.combinations(sorted(s), 2): pair_sup[(a, b)] += 1
    strong = {p for p, s in pair_sup.items() if s >= analyze.STRONG_SUPPORT and max(s / msup[p[0]], s / msup[p[1]]) >= analyze.STRONG_CONF}
    dep = strong | edges | {p for p in pair_sup if pair_sup[p] >= 2}
    return dict(touching=touching, cm=cm, cf=cf, edges=edges, dep=dep, mods=sorted(mods))

def windows(touching):
    if not touching: return {}
    t0 = touching[0]["ct"]; win = collections.defaultdict(list)
    for c in touching: win[(c["ct"] - t0) // (analyze.WINDOW_DAYS * 86400)].append(c)
    return dict(sorted(win.items()))

class Win:
    """Commit x module / commit x file incidence of one window plus dependency adjacencies (dense, fancy-indexed)."""
    def __init__(self, cs, cm, cf, depsets):
        self.n = len(cs)
        ml = sorted(set().union(*[cm[c["h"]] for c in cs])); mi = {m: i for i, m in enumerate(ml)}
        fl = sorted(set().union(*[cf[c["h"]] for c in cs])); fi = {f: i for i, f in enumerate(fl)}
        self.nm, self.nf = len(ml), len(fl)
        self.rm = np.array([j for j, c in enumerate(cs) for m in cm[c["h"]]], int)
        self.cm = np.array([mi[m] for c in cs for m in cm[c["h"]]], int)
        self.rf = np.array([j for j, c in enumerate(cs) for f in cf[c["h"]]], int)
        self.cf = np.array([fi[f] for c in cs for f in cf[c["h"]]], int)
        self.D = []
        for ds in depsets:
            A = np.zeros((self.nm, self.nm), np.float32)
            for a, b in ds:
                if a in mi and b in mi: A[mi[a], mi[b]] = 1; A[mi[b], mi[a]] = 1
            self.D.append(A)
        lab = [c["id"] for c in cs]; u = sorted(set(lab)); self.ndev = len(u)
        self.lab = np.array([u.index(x) for x in lab])
        self.iu = np.triu_indices(self.ndev, 1)

    def counts(self, lab):
        """Returns [(CR, CR & actual) for each dependency set] for one labelling of the commits."""
        DM = np.zeros((self.ndev, self.nm), np.float32); DM[lab[self.rm], self.cm] = 1
        DF = np.zeros((self.ndev, self.nf), np.float32); DF[lab[self.rf], self.cf] = 1
        iu = self.iu
        same = (DM @ DM.T)[iu] > 0
        act = (DF @ DF.T)[iu] > 0
        out = []
        for A in self.D:
            cross = (DM @ A @ DM.T)[iu] > 0
            cr = same | cross; out.append((int(cr.sum()), int((cr & act).sum())))
        return out

def stc_repo(P, nperm, rng):
    W = windows(P["touching"]); cm, cf = P["cm"], P["cf"]
    # prior-window co-change dependencies (support >= 2 in commits of earlier windows, <= 10 modules per commit)
    prior = collections.Counter(); objs = []
    for w, cs in W.items():
        dprior = {p for p, s in prior.items() if s >= 2}
        if len({c["id"] for c in cs}) >= 2:
            objs.append(Win(cs, cm, cf, [P["dep"], dprior, dprior | P["edges"]]))
        for c in cs:
            s = cm[c["h"]]
            if len(s) <= analyze.MAX_MODS_COCHANGE:
                for a, b in itertools.combinations(sorted(s), 2): prior[(a, b)] += 1
    nd = 3
    obs = np.zeros((nd, 2), int)
    for o in objs: obs += np.array(o.counts(o.lab))
    null = np.zeros((nperm, nd, 2), int)
    for b in range(nperm):
        for o in objs:
            null[b] += np.array(o.counts(rng.permutation(o.lab)))
    def r(a): return (a[..., 1] / np.where(a[..., 0] > 0, a[..., 0], np.nan))
    ro = r(obs); rn = r(null)
    res = dict(n_windows_multi_dev=len(objs))
    for k, name in enumerate(["main", "prior_dep", "prior_dep_plus_struct"]):
        res[f"{name}_cr"] = int(obs[k, 0]); res[f"{name}_ca"] = int(obs[k, 1])
        res[f"{name}_stc"] = None if np.isnan(ro[k]) else float(ro[k])
        if nperm and not np.isnan(ro[k]):
            v = rn[:, k]; v = v[~np.isnan(v)]
            res[f"{name}_null_mean"] = float(v.mean()); res[f"{name}_null_p025"] = float(np.percentile(v, 2.5))
            res[f"{name}_null_p975"] = float(np.percentile(v, 97.5))
            res[f"{name}_p_upper"] = float((1 + (v >= ro[k] - 1e-12).sum()) / (1 + len(v)))
            res[f"{name}_null_cr_mean"] = float(null[:, k, 0].mean()); res[f"{name}_null_ca_mean"] = float(null[:, k, 1].mean())
    return res

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("names"); ap.add_argument("out")
    ap.add_argument("--perm", type=int, default=1000); ap.add_argument("--workdir", default=".")
    ap.add_argument("--seed", type=int, default=20261104)
    ap.add_argument("--skip", default="", help="file listing repositories to skip (already processed)")
    a = ap.parse_args()
    names = [l.strip() for l in open(a.names) if l.strip()]
    if a.skip:
        sk = {l.strip() for l in open(a.skip) if l.strip()}; names = [n for n in names if n not in sk]
    fo = gzip.open(a.out + "_commits.csv.gz", "wt", newline="", encoding="utf-8"); w = csv.writer(fo)
    w.writerow(["full_name", "k", "id", "ct", "at", "modules"])
    so = open(a.out + "_stc.jsonl", "w", encoding="utf-8")
    for fn in names:
        try:
            P = prep(fn, a.workdir)
            for i, c in enumerate(P["touching"]):
                w.writerow([fn, i, c["id"], c["ct"], c["at"], "|".join(sorted(P["cm"][c["h"]]))])
            seed = (a.seed + int.from_bytes(fn.encode(), "little")) % (2 ** 32)   # per-repository seed, order-independent
            res = stc_repo(P, a.perm, np.random.default_rng(seed)); res["full_name"] = fn
        except Exception as e:
            import traceback; res = dict(full_name=fn, error=traceback.format_exc()[-600:])
        so.write(json.dumps(res) + "\n"); so.flush(); fo.flush()
    fo.close(); print("DONE")
