"""Aggregate per-repo results: inclusion, strata, bootstrap CIs, robustness table, calibration JSON."""
import json, numpy as np, pandas as pd

B = 2000
RNG = np.random.default_rng(20261104)

def load(tag):
    rows, mods = [], []
    for l in open(f"results_{tag}.jsonl", encoding="utf-8"):
        r = json.loads(l)
        rows.append(r["repo"])
        for m in r.get("modules") or []:
            m = dict(m); m["full_name"] = r["repo"]["full_name"]; mods.append(m)
    return pd.DataFrame(rows), pd.DataFrame(mods)

def included(R):
    return (R.n_nonmerge_human >= 50) & (R.n_humans >= 3) & (R.n_modules >= 2) & (R.n_commits_touching_modules >= 1)

def boot_stat(values, stat=np.mean, b=B, rng=RNG):
    v = np.asarray(pd.Series(values).dropna(), float)
    if len(v) == 0: return (np.nan, np.nan, np.nan, 0)
    idx = rng.integers(0, len(v), (b, len(v)))
    bs = np.array([stat(v[i]) for i in idx]) if stat is not np.mean else v[idx].mean(1)
    return (float(stat(v)), float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5)), len(v))

def cluster_boot_module(M, repos, col, stat=np.median, filt=None, b=B, rng=RNG):
    """Module-level statistic with a cluster (repository) bootstrap."""
    Mm = M[M.full_name.isin(repos)]
    if filt is not None: Mm = Mm[filt(Mm)]
    g = {k: v[col].dropna().values for k, v in Mm.groupby("full_name")}
    keys = [k for k in repos if k in g and len(g[k])]
    if not keys: return (np.nan, np.nan, np.nan, 0)
    allv = np.concatenate([g[k] for k in keys])
    bs = []
    for _ in range(b):
        s = rng.integers(0, len(keys), len(keys))
        bs.append(stat(np.concatenate([g[keys[i]] for i in s])))
    return (float(stat(allv)), float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5)), len(allv))

def dirichlet_mom(X):
    """Method-of-moments Dirichlet fit to rows of X (each row sums to 1)."""
    X = np.asarray(X, float); m = X.mean(0); v = X.var(0, ddof=1)
    s = np.median([(m[k] * (1 - m[k]) / v[k]) - 1 for k in range(X.shape[1]) if v[k] > 0])
    return (m * s).tolist(), float(s)

def beta_mom(x):
    x = np.asarray(pd.Series(x).dropna(), float); x = np.clip(x, 1e-4, 1 - 1e-4)
    m, v = x.mean(), x.var(ddof=1)
    k = m * (1 - m) / v - 1
    return dict(a=float(m * k), b=float((1 - m) * k), mean=float(m), var=float(v), n=int(len(x)))
