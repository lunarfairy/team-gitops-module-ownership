
"""Design analysis for a section-randomised team-vs-individual quasi-experiment with
partial nesting (teams exist only in the team arm). Usage: python sim_design.py <shard> <nshards> <outdir> [reps_scale]"""
import sys, json, time, warnings
import numpy as np
from scipy import stats
warnings.filterwarnings("ignore")
import statsmodels.api as sm
from statsmodels.regression.mixed_linear_model import MixedLM

def make_conditions():
    conds = []
    for J in (20, 28, 40):
        for icc_s in (0.05, 0.10):
            for icc_t in (0.0, 0.10, 0.20):
                for delta in (0.0, 0.3):
                    conds.append(dict(J=J, icc_s=icc_s, icc_t=icc_t, delta=delta, h=1.0))
    # heteroscedastic sensitivity (team-arm residual variance x1.5) at J=28
    for icc_t in (0.0, 0.20):
        for delta in (0.0, 0.3):
            conds.append(dict(J=28, icc_s=0.05, icc_t=icc_t, delta=delta, h=1.5))
    return conds

def teams_for(n, size=4):
    k = max(1, int(round(n / size)))
    lab = np.arange(n) % k
    return lab

def gen(rng, J, icc_s, icc_t, delta, h, nsec=25, r2=0.3, attr=0.10):
    beta = np.sqrt(r2)
    s2e = 1.0 - r2 - icc_s
    T = np.zeros(J, int); T[rng.permutation(J)[:J // 2]] = 1
    rows = []
    team_id = 0
    for s in range(J):
        n = nsec
        x = rng.standard_normal(n)
        v = rng.normal(0, np.sqrt(icc_s))
        if T[s] == 1:
            lab = teams_for(n)
            rng.shuffle(lab)
            k = lab.max() + 1
            u = rng.normal(0, np.sqrt(icc_t), k)[lab] if icc_t > 0 else np.zeros(n)
            e = rng.normal(0, np.sqrt(max(s2e - icc_t, 1e-6) * h), n)
            tid = team_id + lab; team_id += k
            y = delta + beta * x + v + u + e
        else:
            e = rng.normal(0, np.sqrt(s2e), n)
            tid = -1 - (np.arange(n) + s * 1000)   # singleton pseudo-teams
            y = beta * x + v + e
        keep = rng.random(n) > attr
        for i in np.where(keep)[0]:
            rows.append((s, T[s], tid[i], x[i], y[i]))
    a = np.array(rows, float)
    return a[:, 0].astype(int), a[:, 1], a[:, 2].astype(int), a[:, 3], a[:, 4]

def cr2_bm(X, y, cl, cidx=1):
    """OLS with CR2 cluster-robust variance and Bell-McCaffrey (Satterthwaite) df for one coefficient."""
    n, p = X.shape
    XtXi = np.linalg.inv(X.T @ X)
    b = XtXi @ X.T @ y
    e = y - X @ b
    c = np.zeros(p); c[cidx] = 1.0
    meat = np.zeros((p, p))
    groups = np.unique(cl)
    G = np.zeros((n, len(groups)))
    for gi, g in enumerate(groups):
        idx = np.where(cl == g)[0]
        Xg = X[idx]
        Hgg = Xg @ XtXi @ Xg.T
        w, V = np.linalg.eigh(np.eye(len(idx)) - Hgg)
        w = np.clip(w, 1e-12, None)
        A = (V * w ** -0.5) @ V.T
        u = Xg.T @ (A @ e[idx])
        meat += np.outer(u, u)
        v = A @ (Xg @ (XtXi @ c))
        col = -X @ (XtXi @ (Xg.T @ v))
        col[idx] += v
        G[:, gi] = col
    Vb = XtXi @ meat @ XtXi
    se = np.sqrt(Vb[cidx, cidx])
    lam = np.linalg.eigvalsh(G.T @ G)
    df = lam.sum() ** 2 / (lam ** 2).sum()
    return b[cidx], se, df

def fit_lmm(y, X, sec, team, T, nested):
    if nested:
        # team random effect only in the team arm (partially nested); individual-arm students get no team column
        tm = np.where(T == 1, team, -1)
        exog_vc = {"team": {}}
        for s in np.unique(sec):
            m = sec == s
            ids = np.unique(tm[m][tm[m] >= 0])
            if len(ids):
                exog_vc["team"][s] = (tm[m][:, None] == ids[None, :]).astype(float)
            else:
                exog_vc["team"][s] = np.zeros((m.sum(), 1))
        mod = MixedLM(y, X, groups=sec, exog_vc=exog_vc)
    else:
        mod = MixedLM(y, X, groups=sec)
    r = mod.fit(reml=True)
    return float(r.fe_params[1]), float(r.bse_fe[1]), bool(r.converged)


from scipy.optimize import minimize

def _blocks(y, X, sec, team, T, nested):
    B = []
    for s in np.unique(sec):
        m = np.where(sec == s)[0]
        Zt = None
        if nested and T[m[0]] == 1:
            ids = np.unique(team[m]); Zt = (team[m][:, None] == ids[None, :]).astype(float)
        B.append((y[m], X[m], Zt))
    return B

def reml_fit(y, X, sec, team, T, nested):
    """REML for y = Xb + section RI (+ team RI in team-arm sections only) + e.
    Parameterised by log variance ratios relative to the residual variance (profiled)."""
    B = _blocks(y, X, sec, team, T, nested)
    n, p = X.shape
    def parts(th):
        rs = np.exp(th[0]); rt = np.exp(th[1]) if nested else 0.0
        XtVX = np.zeros((p, p)); XtVy = np.zeros(p); ytVy = 0.0; logdet = 0.0
        for yb, Xb, Zt in B:
            k = len(yb)
            V = np.eye(k) + rs * np.ones((k, k))
            if Zt is not None and rt > 0: V += rt * (Zt @ Zt.T)
            L = np.linalg.cholesky(V)
            logdet += 2 * np.log(np.diag(L)).sum()
            Xi = np.linalg.solve(L, Xb); yi = np.linalg.solve(L, yb)
            XtVX += Xi.T @ Xi; XtVy += Xi.T @ yi; ytVy += yi @ yi
        return XtVX, XtVy, ytVy, logdet
    def nll(th):
        XtVX, XtVy, ytVy, logdet = parts(th)
        b = np.linalg.solve(XtVX, XtVy)
        rss = ytVy - XtVy @ b
        s2 = rss / (n - p)
        sign, ld = np.linalg.slogdet(XtVX)
        return 0.5 * ((n - p) * np.log(s2) + logdet + ld)
    th0 = np.array([np.log(0.1), np.log(0.1)])
    best = None
    for start in (th0, np.array([np.log(0.02), np.log(0.3)])):
        r = minimize(nll if nested else (lambda t: nll(np.array([t[0], -30.0]))), start if nested else start[:1],
                     method="L-BFGS-B", bounds=[(-12, 3)] * (2 if nested else 1))
        if best is None or r.fun < best.fun: best = r
    th = best.x if nested else np.array([best.x[0], -30.0])
    XtVX, XtVy, ytVy, logdet = parts(th)
    b = np.linalg.solve(XtVX, XtVy)
    s2 = (ytVy - XtVy @ b) / (n - p)
    cov = s2 * np.linalg.inv(XtVX)
    return float(b[1]), float(np.sqrt(cov[1, 1])), bool(best.success)

def reml_fast(y, X, sec, team, T, nested):
    """Closed-form (Woodbury) REML for section RI + team RI in team-arm sections only."""
    n, p = X.shape
    M = np.column_stack([X, y])
    tm = np.where((T == 1) & nested, team, -1)
    # team index: team-arm teams get their own id; others are singletons with no team variance
    tid = np.where(tm >= 0, tm, 10**7 + np.arange(n))
    ut, tinv = np.unique(tid, return_inverse=True)
    has_team = np.zeros(len(ut), bool); has_team[tinv[tm >= 0]] = True
    mt = np.bincount(tinv).astype(float)
    St = np.zeros((len(ut), M.shape[1])); np.add.at(St, tinv, M)
    us, sinv = np.unique(sec, return_inverse=True)
    t_sec = np.zeros(len(ut), int); t_sec[tinv] = sinv
    MtM = M.T @ M
    def parts(th):
        rs = np.exp(th[0]); rt = np.exp(th[1]) if nested else 0.0
        wt = np.where(has_team, rt / (1 + rt * mt), 0.0)
        A = MtM - (St * wt[:, None]).T @ St                # M' D^-1 M
        g = St * (1 - wt * mt)[:, None]                    # per-team contribution to 1' D^-1 M
        G = np.zeros((len(us), M.shape[1])); np.add.at(G, t_sec, g)
        h = np.bincount(t_sec, weights=mt * (1 - wt * mt))  # 1' D^-1 1 per section
        c = rs / (1 + rs * h)
        A = A - (G * c[:, None]).T @ G
        logdet = np.log1p(np.where(has_team, rt * mt, 0.0)).sum() + np.log1p(rs * h).sum()
        return A[:p, :p], A[:p, p], A[p, p], logdet
    def nll(th):
        XtVX, XtVy, ytVy, logdet = parts(th)
        b = np.linalg.solve(XtVX, XtVy)
        s2 = (ytVy - XtVy @ b) / (n - p)
        return 0.5 * ((n - p) * np.log(s2) + logdet + np.linalg.slogdet(XtVX)[1])
    if nested:
        best = None
        for st in ([np.log(0.1), np.log(0.1)], [np.log(0.02), np.log(0.3)], [np.log(0.2), np.log(0.01)]):
            r = minimize(nll, np.array(st), method="L-BFGS-B", bounds=[(-12, 3)] * 2)
            if best is None or r.fun < best.fun: best = r
        th = best.x
    else:
        best = minimize(lambda t: nll(np.array([t[0], -30.0])), np.array([np.log(0.1)]), method="L-BFGS-B", bounds=[(-12, 3)])
        th = np.array([best.x[0], -30.0])
    XtVX, XtVy, ytVy, logdet = parts(th)
    b = np.linalg.solve(XtVX, XtVy)
    s2 = (ytVy - XtVy @ b) / (n - p)
    cov = s2 * np.linalg.inv(XtVX)
    return float(b[1]), float(np.sqrt(cov[1, 1])), bool(best.success), float(best.fun), th

def run_cell(rng, cond, reps, do_lmm):
    J = cond["J"]
    out = {k: [] for k in ["ols_p", "cr2bm_p", "cr2t_p", "lmmS_p", "lmmSt_p", "lmmPN_p", "lmmPNt_p", "est", "conv"]}
    for r in range(reps):
        sec, T, team, x, y = gen(rng, **cond)
        X = np.column_stack([np.ones_like(y), T, x])
        # OLS naive
        XtXi = np.linalg.inv(X.T @ X); b = XtXi @ X.T @ y; e = y - X @ b
        s2 = e @ e / (len(y) - 3); se0 = np.sqrt(s2 * XtXi[1, 1])
        out["ols_p"].append(2 * stats.t.sf(abs(b[1] / se0), len(y) - 3))
        bb, se, df = cr2_bm(X, y, sec)
        out["cr2bm_p"].append(2 * stats.t.sf(abs(bb / se), df))
        out["cr2t_p"].append(2 * stats.t.sf(abs(bb / se), J - 2))
        out["est"].append(bb)
        if do_lmm:
            try:
                b1, s1, c1 = reml_fast(y, X, sec, team, T, nested=False)[:3]
                out["lmmS_p"].append(2 * stats.norm.sf(abs(b1 / s1))); out["lmmSt_p"].append(2 * stats.t.sf(abs(b1 / s1), J - 2))
            except Exception:
                out["lmmS_p"].append(np.nan); out["lmmSt_p"].append(np.nan)
            try:
                b2, s2_, c2 = reml_fast(y, X, sec, team, T, nested=True)[:3]
                out["lmmPN_p"].append(2 * stats.norm.sf(abs(b2 / s2_)))
                out["lmmPNt_p"].append(2 * stats.t.sf(abs(b2 / s2_), J - 2))
                out["conv"].append(c2)
            except Exception:
                out["lmmPN_p"].append(np.nan); out["lmmPNt_p"].append(np.nan); out["conv"].append(False)
    return out

if __name__ == "__main__":
    shard, nsh, outdir = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    reps = int(sys.argv[4]) if len(sys.argv) > 4 else 1000
    conds = make_conditions()
    res = []
    t0 = time.time()
    for ci, cond in enumerate(conds):
        my = [r for r in range(reps) if r % nsh == shard]
        if not my: continue
        rng = np.random.default_rng([20261104, ci, shard])
        o = run_cell(rng, cond, len(my), do_lmm=True)
        res.append(dict(ci=ci, cond=cond, out={k: [float(v) for v in vv] for k, vv in o.items()}))
        with open(f"{outdir}/progress_{shard}.txt", "w") as f:
            f.write(f"{ci+1}/{len(conds)} {time.time()-t0:.0f}s\n")
    json.dump(res, open(f"{outdir}/part_{shard}.json", "w"))
