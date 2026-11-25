
"""Design analysis v2 (revision): protocol-matched section-allocated team-vs-individual comparison.
Features: variable section sizes, cohort/institution blocks with block effects and within-block allocation,
instructor effects (2 sections per instructor), section and team intraclass correlations, pretest R^2,
MCAR or differential attrition, optional contamination. Analyses: naive OLS; OLS with block indicators and
CR2/Bell-McCaffrey df clustered by section; partially nested REML (Woodbury) with t(J-2-B+1).
python sim_design_v2.py <shard> <nshards> <outdir> <cells.json>"""
import sys, json, time
import numpy as np
from scipy import stats
from scipy.optimize import minimize

def gen(rng, J, icc_s, icc_t, delta, r2=0.3, size_lo=25, size_hi=25, blocks=1, block_sd=0.0, icc_i=0.0,
        attr=0.10, diff_attr=0.0, attr_slope=0.0, contam=0.0, team_size=4, h=1.0):
    beta = np.sqrt(r2); s2e = 1.0 - r2 - icc_s - icc_i
    blk = np.arange(J) % blocks
    T = np.zeros(J, int)
    for b in range(blocks):
        idx = np.where(blk == b)[0]; idx = rng.permutation(idx)
        T[idx[: len(idx) // 2]] = 1
    bfx = rng.normal(0, block_sd, blocks)
    n_instr = int(np.ceil(J / 2)); ifx = rng.normal(0, np.sqrt(icc_i), n_instr) if icc_i > 0 else np.zeros(n_instr)
    instr = rng.permutation(np.arange(J) // 2)
    sec, Tv, team, X, Y, B = [], [], [], [], [], []
    tid0 = 0
    for s in range(J):
        n = int(rng.integers(size_lo, size_hi + 1))
        x = rng.standard_normal(n)
        v = rng.normal(0, np.sqrt(icc_s)) + bfx[blk[s]] + ifx[instr[s]]
        if T[s] == 1:
            k = max(1, int(round(n / team_size))); lab = rng.permutation(np.arange(n) % k)
            u = rng.normal(0, np.sqrt(icc_t), k)[lab] if icc_t > 0 else np.zeros(n)
            e = rng.normal(0, np.sqrt(max(s2e - icc_t, 1e-6) * h), n)
            y = delta + beta * x + v + u + e; tid = tid0 + lab; tid0 += k
        else:
            e = rng.normal(0, np.sqrt(s2e), n)
            y = beta * x + v + e
            if contam > 0:
                y = y + delta * 0.5 * (rng.random(n) < contam)
            tid = -1 - (np.arange(n) + s * 1000)
        p_drop = attr + diff_attr * T[s] - attr_slope * 0.05 * x
        keep = rng.random(n) > np.clip(p_drop, 0, 0.9)
        sec.append(np.full(keep.sum(), s)); Tv.append(np.full(keep.sum(), T[s])); team.append(tid[keep])
        X.append(x[keep]); Y.append(y[keep]); B.append(np.full(keep.sum(), blk[s]))
    return (np.concatenate(sec), np.concatenate(Tv).astype(float), np.concatenate(team), np.concatenate(X),
            np.concatenate(Y), np.concatenate(B))

def cr2_bm(X, y, cl, cidx=1):
    n, p = X.shape
    XtXi = np.linalg.inv(X.T @ X); b = XtXi @ X.T @ y; e = y - X @ b
    c = np.zeros(p); c[cidx] = 1.0
    meat = np.zeros((p, p)); groups = np.unique(cl); G = np.zeros((n, len(groups)))
    for gi, g in enumerate(groups):
        idx = np.where(cl == g)[0]; Xg = X[idx]
        w, V = np.linalg.eigh(np.eye(len(idx)) - Xg @ XtXi @ Xg.T); w = np.clip(w, 1e-12, None)
        A = (V * w ** -0.5) @ V.T
        u = Xg.T @ (A @ e[idx]); meat += np.outer(u, u)
        v = A @ (Xg @ (XtXi @ c)); col = -X @ (XtXi @ (Xg.T @ v)); col[idx] += v; G[:, gi] = col
    Vb = XtXi @ meat @ XtXi; lam = np.linalg.eigvalsh(G.T @ G)
    return b[cidx], np.sqrt(Vb[cidx, cidx]), lam.sum() ** 2 / (lam ** 2).sum()

def reml_pn(y, X, sec, team, T):
    n, p = X.shape; M = np.column_stack([X, y])
    tm = np.where(T == 1, team, -1); tid = np.where(tm >= 0, tm, 10**7 + np.arange(n))
    ut, tinv = np.unique(tid, return_inverse=True); has = np.zeros(len(ut), bool); has[tinv[tm >= 0]] = True
    mt = np.bincount(tinv).astype(float); St = np.zeros((len(ut), M.shape[1])); np.add.at(St, tinv, M)
    us, sinv = np.unique(sec, return_inverse=True); t_sec = np.zeros(len(ut), int); t_sec[tinv] = sinv
    MtM = M.T @ M
    def parts(th):
        rs, rt = np.exp(th[0]), np.exp(th[1]); wt = np.where(has, rt / (1 + rt * mt), 0.0)
        A = MtM - (St * wt[:, None]).T @ St; g = St * (1 - wt * mt)[:, None]
        Gm = np.zeros((len(us), M.shape[1])); np.add.at(Gm, t_sec, g)
        hh = np.bincount(t_sec, weights=mt * (1 - wt * mt)); cc = rs / (1 + rs * hh)
        A = A - (Gm * cc[:, None]).T @ Gm
        ld = np.log1p(np.where(has, rt * mt, 0.0)).sum() + np.log1p(rs * hh).sum()
        return A[:p, :p], A[:p, p], A[p, p], ld
    def nll(th):
        a, bb, cc, ld = parts(th); b = np.linalg.solve(a, bb); s2 = (cc - bb @ b) / (n - p)
        return 0.5 * ((n - p) * np.log(s2) + ld + np.linalg.slogdet(a)[1])
    best = None
    for st in ([np.log(0.1), np.log(0.1)], [np.log(0.02), np.log(0.3)], [np.log(0.2), np.log(0.01)]):
        r = minimize(nll, np.array(st), method="L-BFGS-B", bounds=[(-12, 3)] * 2)
        if best is None or r.fun < best.fun: best = r
    a, bb, cc, ld = parts(best.x); b = np.linalg.solve(a, bb); s2 = (cc - bb @ b) / (n - p)
    return float(b[1]), float(np.sqrt(s2 * np.linalg.inv(a)[1, 1])), bool(best.success)

def one(rng, cell, do_pn):
    kw = {k: v for k, v in cell.items() if k not in ("id", "reps", "pn")}
    sec, T, team, x, y, B = gen(rng, **kw)
    J = cell["J"]; blocks = cell.get("blocks", 1)
    D = [np.ones_like(y), T, x] + [(B == b).astype(float) for b in range(1, blocks)]
    X = np.column_stack(D)
    XtXi = np.linalg.inv(X.T @ X); b = XtXi @ X.T @ y; e = y - X @ b
    se0 = np.sqrt(e @ e / (len(y) - X.shape[1]) * XtXi[1, 1])
    out = {"ols_p": 2 * stats.t.sf(abs(b[1] / se0), len(y) - X.shape[1])}
    bb, se, df = cr2_bm(X, y, sec)
    out["cr2bm_p"] = 2 * stats.t.sf(abs(bb / se), df); out["est"] = bb; out["se"] = se; out["df"] = df
    out["ci_width"] = 2 * stats.t.ppf(0.975, df) * se
    if do_pn:
        b2, s2, conv = reml_pn(y, X, sec, team, T)
        dfp = J - 2 - (blocks - 1)
        out["pnt_p"] = 2 * stats.t.sf(abs(b2 / s2), dfp); out["pn_conv"] = conv
    return out

if __name__ == "__main__":
    shard, nsh, outdir = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    cells = json.load(open(sys.argv[4]))
    res = []; t0 = time.time()
    for cell in cells:
        if cell["id"] % nsh != shard: continue
        rng = np.random.default_rng([20261111, cell["id"]])
        acc = {}
        for r in range(cell["reps"]):
            o = one(rng, cell, cell.get("pn", False))
            for k, v in o.items(): acc.setdefault(k, []).append(float(v))
        res.append(dict(cell=cell, out=acc))
        with open(f"{outdir}/progress_{shard}.txt", "w") as f: f.write(f"{len(res)} cells {time.time()-t0:.0f}s\n")
    json.dump(res, open(f"{outdir}/part_{shard}.json", "w"))
