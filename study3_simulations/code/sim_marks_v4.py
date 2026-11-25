
"""Study 3a (revision v3): individual-contribution estimators under explicit models of
(i) the repository attribution-error kernel, (ii) commit volume and granularity, and (iii) viva measurement and viva policy.
python sim_marks_v3.py <config.json> <out_prefix>
All rates are reported with Monte Carlo standard errors."""
import sys, json
import numpy as np, pandas as pd

N = 4; FR_TRUE = 0.10; HONEST = 0.125

def draw_shares(rng, scen, top4, R):
    if scen in ("balanced", "noncommit_reviewer"): return rng.dirichlet(np.full(N, 8.0), R)
    if scen == "balanced_a4": return rng.dirichlet(np.full(N, 4.0), R)
    if scen == "balanced_a16": return rng.dirichlet(np.full(N, 16.0), R)
    if scen == "free_rider_wide":
        fr = rng.uniform(0.00, 0.10, R); rest = rng.dirichlet(np.full(N - 1, 8.0), R) * (1 - fr)[:, None]
        return rng.permuted(np.column_stack([fr, rest]), axis=1)
    if scen in top4:
        S = np.array(top4[scen], float); s = S[rng.integers(len(S), size=R)]
        s = rng.permuted(s, axis=1); return s / s.sum(1, keepdims=True)
    if scen == "free_rider":
        fr = rng.uniform(0.02, 0.08, R); rest = rng.dirichlet(np.full(N - 1, 8.0), R) * (1 - fr)[:, None]
        return rng.permuted(np.column_stack([fr, rest]), axis=1)
    if scen == "dominant":
        d = rng.uniform(0.50, 0.65, R); rest = rng.dirichlet(np.full(N - 1, 4.0), R) * (1 - d)[:, None]
        return rng.permuted(np.column_stack([d, rest]), axis=1)
    raise ValueError(scen)

def peer(rng, c, kappa=0.6, sd=0.6, coll=None):
    R = c.shape[0]; lat = 4 * c - 1.0
    if coll is None: coll = np.zeros(R, bool)
    mu = 4.0 + rng.normal(0, 0.3, (R, N, 1)) + kappa * 2.0 * lat[:, None, :] * (~coll)[:, None, None]
    r = np.clip(np.round(mu + rng.normal(0, sd, (R, N, N))), 1, 5)
    r = np.where(np.eye(N, dtype=bool)[None], 0.0, r)
    w = r / r.sum(2, keepdims=True); recv = w.sum(1) / (N - 1)
    return recv / recv.sum(1, keepdims=True)

def git(rng, c, units, sig_g, eps, kernel, gamer=None, scale=None):
    """Commit-count shares. Granularity factor g ~ lognormal normalised to mean 1.
    kernel: uniform (misattributed commits go to a random teammate), merger (to the team's merger;
    the lowest contributor is the merger in half of the teams), concentrated (to one random teammate per team),
    dropped (misattributed commits are lost)."""
    R = c.shape[0]
    g = np.exp(rng.normal(0, sig_g, (R, N)) - sig_g ** 2 / 2)
    if gamer is not None:
        idx = np.where(gamer >= 0)[0]; g[idx, gamer[idx]] *= 3.0
    k = rng.poisson(c * units * g * (1.0 if scale is None else scale))
    mis = rng.binomial(k, eps); obs = (k - mis).astype(float)
    if kernel == "uniform":
        for i in range(N):
            others = [x for x in range(N) if x != i]
            m = rng.multinomial(mis[:, i], np.full(N - 1, 1 / (N - 1)))
            for jj, x in enumerate(others): obs[:, x] += m[:, jj]
    elif kernel in ("merger", "merger_opener", "concentrated"):
        if kernel == "merger":
            low = c.argmin(1); rnd = rng.integers(0, N, R)
            rec = np.where(rng.random(R) < 0.5, low, rnd)
        elif kernel == "merger_opener":
            # misattributed commits go to the PR opener's merger: the opener (top contributor proxy) in 60% of teams, else a random teammate
            top = c.argmax(1); rnd = rng.integers(0, N, R)
            rec = np.where(rng.random(R) < 0.6, top, rnd)
        else:
            rec = rng.integers(0, N, R)
        tot_mis = mis.sum(1)
        # credit from the recipient's own misattributed commits stays with the recipient
        obs[np.arange(R), rec] += tot_mis - mis[np.arange(R), rec] + mis[np.arange(R), rec]
    elif kernel == "dropped":
        pass
    else: raise ValueError(kernel)
    tot = obs.sum(1, keepdims=True)
    return np.where(tot > 0, obs / np.where(tot > 0, tot, 1), 1 / N)

def viva_measure(rng, c, ge, sd, shrink, rho, p_coach, bias_frac=0.0, bias=-0.05, n_exam=1, icc=0.0):
    """Viva judgement of each member's share: v = c + shrink*(1/N - c) + rho*(ge - c) + sd*z;
    with probability p_coach a true free-rider is coached and presents at a share of 0.20."""
    shared = np.sqrt(icc) * sd * rng.normal(0, 1, c.shape)
    indiv = np.mean([np.sqrt(1 - icc) * sd * rng.normal(0, 1, c.shape) for _ in range(n_exam)], axis=0)
    v = c + shrink * (1 / N - c) + rho * (ge - c) + shared + indiv
    if bias_frac > 0:
        v = v + np.where(rng.random(c.shape) < bias_frac, bias, 0.0)
    if p_coach > 0:
        coach = (c < FR_TRUE) & (rng.random(c.shape) < p_coach)
        v = np.where(coach, 0.20, v)
    v = np.clip(v, 0, None); s = v.sum(1, keepdims=True)
    return np.where(s > 0, v / np.where(s > 0, s, 1), 1 / N)

def grade(s_, M, rule):
    f = 4 * s_
    if rule == "deadband":   # uncapped rule with no adjustment while 0.8 <= 4*share <= 1.2
        f = np.where((f >= 0.8) & (f <= 1.2), 1.0, np.clip(f, 0.0, 1.2))
        return M[:, None] * f
    return M[:, None] * (np.clip(f, 0.8, 1.2) if rule == "capped" else np.clip(f, 0.0, 1.2))

def summarise(est, c, flag, examined_students, examined_teams, minutes, M=None, watch=None):
    R = c.shape[0]; tfr = c < FR_TRUE; hon = c >= HONEST
    mae = np.abs(est - c).mean(1)
    def rate(num, den):
        p = num.sum() / max(den.sum(), 1); n = den.sum()
        return float(p), float(np.sqrt(p * (1 - p) / max(n, 1)))
    sens, sens_se = rate(flag & tfr, tfr); ffr, ffr_se = rate(flag & hon, hon)
    ex_hon, _ = rate(examined_students & hon, hon)
    return dict(mae_pp=float(100 * mae.mean()), mae_pp_se=float(100 * mae.std(ddof=1) / np.sqrt(R)),
                fr_sens=sens, fr_sens_se=sens_se, fr_fpr=ffr, fr_fpr_se=ffr_se,
                share_contributors_examined=ex_hon, teams_examined=float(examined_teams.mean()),
                examiner_hours_per_100_teams=float(minutes.mean() * 100 / 60), n_true_fr=int(tfr.sum()),
                **grade_metrics(est, c, M, hon), **watch_metrics(flag, watch))

def grade_metrics(est, c, M, hon):
    if M is None: return {}
    out = {}
    for rule in ("capped", "uncapped", "deadband"):
        err = grade(est, M, rule) - grade(c, M, rule)
        out[f"p_abs_mark_err_gt5_{rule}"] = float((np.abs(err) > 5).mean())
        out[f"p_contrib_downgraded_gt5_{rule}"] = float(((err < -5) & hon).sum() / max(hon.sum(), 1))
        out[f"mean_abs_mark_err_{rule}"] = float(np.abs(err).mean())
    return out

def watch_metrics(flag, watch):
    if watch is None: return {}
    return {"fpr_noncommit_member": float(flag[np.arange(flag.shape[0]), watch].mean())}

def evaluate(rng, c, pe, ge, viva_kw, policy, thr=0.125, team_min=15.0, student_min=8.0, budget_rate=None, M=None, watch=None):
    R = c.shape[0]
    fu = 0.5 * pe + 0.5 * ge
    peerflag = (pe * N) < 0.80; gitflag = ge < thr
    v = viva_measure(rng, c, ge, **viva_kw)
    out = {}
    if policy == "team_on_git_flag":
        t = gitflag.any(1); est = np.where(t[:, None], v, fu)
        out = summarise(est, c, est < thr, np.repeat(t[:, None], N, 1), t, t * team_min, M=M, watch=watch)
    elif policy == "team_on_git_flag_blend":
        t = gitflag.any(1); est = np.where(t[:, None], 0.5 * v + 0.5 * ge, fu)
        out = summarise(est, c, est < thr, np.repeat(t[:, None], N, 1), t, t * team_min, M=M, watch=watch)
    elif policy == "student_on_flag":
        # only students flagged by either source are examined; their share is replaced by the viva share,
        # teammates keep the fused estimate, then shares are renormalised
        f = peerflag | gitflag
        est = np.where(f, v, fu); est = est / est.sum(1, keepdims=True)
        out = summarise(est, c, est < thr, f, f.any(1), f.sum(1) * student_min, M=M, watch=watch)
    elif policy == "random_budget_matched":
        t = rng.random(R) < budget_rate; est = np.where(t[:, None], v, fu)
        flag = np.where(t[:, None], est < thr, gitflag & peerflag)
        out = summarise(est, c, flag, np.repeat(t[:, None], N, 1), t, t * team_min, M=M, watch=watch)
    elif policy == "universal":
        t = np.ones(R, bool); est = v
        out = summarise(est, c, est < thr, np.repeat(t[:, None], N, 1), t, t * team_min, M=M, watch=watch)
    return out

def scenario_draw(rng, sc, top4, R):
    c = draw_shares(rng, sc, top4, R)
    scale, watch = None, None
    if sc == "noncommit_reviewer":
        watch = rng.integers(0, N, R)
        scale = np.ones((R, N)); scale[np.arange(R), watch] = 0.7   # 30% of this member's true share is review/design work without commits
    M = rng.uniform(55, 90, R)
    return c, scale, watch, M

def run(cfg):
    rng = np.random.default_rng(cfg.get("seed", 20261111))
    top4 = cfg["top4"]; reps = cfg["reps"]; rows = []
    scen = cfg.get("scenarios", ["balanced"] + list(top4) + ["free_rider", "dominant"])
    def base_rows(tag, c, pe, ge, extra, M, watch):
        fu = 0.5 * pe + 0.5 * ge; thr = 0.125
        R = c.shape[0]; none = np.zeros((R, N), bool); z = np.zeros(R)
        for m, e, flag in (("equal", np.full_like(c, 1 / N), np.zeros_like(c, bool)), ("peer", pe, pe * N < 0.8),
                           ("git", ge, ge < thr), ("fused", fu, fu < thr)):
            rows.append(dict(grid=tag, estimator=m, **extra, **summarise(e, c, flag, none, z.astype(bool), z, M=M, watch=watch)))
    def viva_cols(vk):
        return {f"viva_{k}": v for k, v in vk.items()}
    g1 = cfg["G1"]
    for sc in scen:
        c, scale, watch, M = scenario_draw(rng, sc, top4, reps); pe = peer(rng, c)
        ge = git(rng, c, g1["units"], g1["sig_g"], g1["eps"], g1["kernel"], scale=scale)
        ex = dict(scenario=sc, eps=g1["eps"], kernel=g1["kernel"], units=g1["units"])
        base_rows("G1", c, pe, ge, ex, M, watch)
        br = float((ge < 0.125).any(1).mean())
        for vk in g1["viva"]:
            for pol in ["team_on_git_flag", "team_on_git_flag_blend", "student_on_flag", "universal", "random_budget_matched"]:
                r = evaluate(rng, c, pe, ge, vk, pol, budget_rate=br, M=M, watch=watch)
                rows.append(dict(grid="G1", estimator=pol, **ex, **viva_cols(vk), **r))
    g2 = cfg["G2"]
    for sc in g2.get("scenarios", scen):
        c, scale, watch, M = scenario_draw(rng, sc, top4, reps); pe = peer(rng, c)
        for kern in g2["kernels"]:
            for eps in g2["eps"]:
                for units in g2["units"]:
                    ge = git(rng, c, units, g2["sig_g"], eps, kern, scale=scale)
                    ex = dict(scenario=sc, eps=eps, kernel=kern, units=units)
                    base_rows("G2", c, pe, ge, ex, M, watch)
                    for pol in ["team_on_git_flag", "team_on_git_flag_blend", "student_on_flag"]:
                        r = evaluate(rng, c, pe, ge, g2["viva"], pol, M=M, watch=watch)
                        rows.append(dict(grid="G2", estimator=pol, **ex, **viva_cols(g2["viva"]), **r))
    g3 = cfg["G3"]
    for rname, kw in g3["regimes"].items():
        for sc in scen:
            c, scale, watch, M = scenario_draw(rng, sc, top4, reps)
            coll = (rng.random(reps) < kw.get("p_coll", 0)) & (sc == "free_rider")
            gm = np.where(rng.random(reps) < kw.get("p_gamer", 0), c.argmin(1), -1)
            pe = peer(rng, c, kappa=kw.get("kappa", 0.6), coll=coll)
            ge = git(rng, c, g1["units"], kw.get("sig_g", g1["sig_g"]), g1["eps"], g1["kernel"], gamer=gm, scale=scale)
            ex = dict(scenario=sc, eps=g1["eps"], kernel=g1["kernel"], units=g1["units"])
            base_rows("G3:" + rname, c, pe, ge, ex, M, watch)
            for pol in ["team_on_git_flag", "team_on_git_flag_blend", "student_on_flag"]:
                r = evaluate(rng, c, pe, ge, g2["viva"], pol, M=M, watch=watch)
                rows.append(dict(grid="G3:" + rname, estimator=pol, **ex, **viva_cols(g2["viva"]), **r))
    return pd.DataFrame(rows)

if __name__ == "__main__":
    cfg = json.load(open(sys.argv[1]))
    df = run(cfg); df.to_csv(sys.argv[2] + ".csv", index=False)
