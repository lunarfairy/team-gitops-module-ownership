"""Study 2 revision analyses: one driver that rebuilds every revision table/number from files.
usage: python revision_analysis.py [--data data] [--out out]
Inputs in --data: per_repo.csv, per_module.csv (original analysis), candidates.jsonl, stage1_summary_public.csv,
owner_types.jsonl, stc_null.jsonl, commits_integrated.csv.gz, results_lines120.jsonl, results_commits_sub120.jsonl,
pr_validation.jsonl, audit_sample.json, audit_llm_raw.json, integrated_screen_llm.json, results_main_repro.jsonl,
results_main.jsonl (original; optional, for the reproduction check).
Every bootstrap: rev_lib.boot_idx (B = 2000, seed 20261104, one index matrix per population shared by all measures)."""
import os, sys, re, json, argparse, collections
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rev_lib as RL, windows as WN
from statsmodels.stats.proportion import proportion_confint

ap = argparse.ArgumentParser(); ap.add_argument("--data", default="data"); ap.add_argument("--out", default="out")
a = ap.parse_args(); D = lambda f: os.path.join(a.data, f); os.makedirs(a.out, exist_ok=True); O = lambda f: os.path.join(a.out, f)
NUM = {}

# ------------------------------------------------------------------ base tables
PR = pd.read_csv(D("per_repo.csv")); PM = pd.read_csv(D("per_module.csv"))
C = pd.read_json(D("candidates.jsonl"), lines=True).set_index("full_name")
AM = PM[PM.n_commits >= 5]
modagg = AM.groupby("full_name").agg(n_act=("module", "size"), n_own50=("top_share", lambda s: (s >= 0.5).sum()),
                                     n_own50s=("top_share", lambda s: (s > 0.5).sum()), n_tie50=("top_share", lambda s: (s == 0.5).sum()))
R = PR[PR.included == True].set_index("full_name").join(modagg)
for c in ["n_act", "n_own50", "n_own50s", "n_tie50"]: R[c] = R[c].fillna(0)
R["edge_diff"] = R.p_strong_given_edge - R.p_strong_given_noedge
R["share_modules_owner_gt50"] = R.n_own50s / R.n_act.replace(0, np.nan)
R["has_codeowners_f"] = R.has_codeowners.astype(float)
R["co_module_rule"] = (R.codeowners_module_rules.fillna(0) > 0).astype(float)
ag2 = PM[PM.full_name.isin(R.index)].groupby("full_name").agg(mod_edges=("n_local_module_edges", "sum"), mod_rs=("n_remote_state", "sum"),
                                                              mod_backend=("has_backend", "sum"))
R = R.join(ag2)
R["linked"] = (R.mod_edges > 0) | (R.mod_rs > 0)
R["linked_v1"] = (R.n_local_module_edges.fillna(0) > 0) | (R.n_remote_state_refs.fillna(0) > 0)
ot = pd.read_json(D("owner_types.jsonl"), lines=True).set_index("full_name").owner_type
R["owner_type"] = R.index.map(ot)
KW = re.compile(r"\b(courses?|tutorials?|workshops?|trainings?|labs?|assignments?|homeworks?|university|universities|students?|bootcamps?|examples?|demos?)\b", re.I)
def kwhits(fn):
    c = C.loc[fn]; f = {"name": re.sub(r"[-_.]", " ", fn.split("/")[1]), "description": c.description or "", "topics": " ".join(c.topics or [])}
    return ";".join(f"{k}:{','.join(sorted({m.lower() for m in KW.findall(v)}))}" for k, v in f.items() if KW.search(v))
R["keyword_hits"] = [kwhits(fn) for fn in R.index]; R["keyword_flag"] = R.keyword_hits != ""
SCR = json.load(open(D("integrated_screen_llm.json")))
R["screen_connected_deployment"] = R.index.map(lambda n: SCR.get(n, {}).get("connected_deployment"))
R["screen_educational_demo"] = R.index.map(lambda n: SCR.get(n, {}).get("educational_demo"))
R["screen_environment_duplicate"] = R.index.map(lambda n: SCR.get(n, {}).get("environment_duplicate"))
R["screen_primary_type"] = R.index.map(lambda n: SCR.get(n, {}).get("primary_type"))
R["screen_flag"] = R.index.map(lambda n: (not SCR[n]["connected_deployment"]) or bool(SCR[n]["educational_demo"]) if n in SCR else np.nan)
INT = sorted(R[R.stratum == "integrated"].index); assert len(INT) == 252
Ri = R.loc[INT]

MEAS = [("med_top", "Module top-contributor share (repo mean of medians)", "median_module_top_share", "mean"),
        ("own50_repo", "Active modules with owner ≥ 50% (repo mean)", "share_modules_owner_ge50", "mean"),
        ("own50_pooled", "Active modules with owner ≥ 50% (pooled over modules)", ("n_own50", "n_act"), "ratio"),
        ("own50s_repo", "Owner above 50%, exact 50% ties excluded (repo mean)", "share_modules_owner_gt50", "mean"),
        ("own50s_pooled", "Owner above 50%, exact 50% ties excluded (pooled)", ("n_own50s", "n_act"), "ratio"),
        ("xmod_commit", "Cross-module commit share", "cross_module_commit_share", "mean"),
        ("xmod_pr", "Cross-module PR share", "cross_module_pr_share", "mean"),
        ("p_edge", "P(strong co-change), referenced pairs", "p_strong_given_edge", "mean"),
        ("p_noedge", "P(strong co-change), unreferenced pairs", "p_strong_given_noedge", "mean"),
        ("edge_diff", "Referenced minus unreferenced", "edge_diff", "mean"),
        ("stc", "Socio-technical congruence (STC)", "stc", "mean"),
        ("pr_commit", "PR commit share", "pr_commit_share", "mean"),
        ("squash", "Squash share", "squash_share", "mean"),
        ("codeowners", "CODEOWNERS present", "has_codeowners_f", "mean"),
        ("co_modrule", "CODEOWNERS rule naming a module path", "co_module_rule", "mean"),
        ("truck", "Truck factor (mean)", "truck_factor", "mean"),
        ("top_owner_mod", "Share of active modules owned by the most frequent owner", "top_owner_module_share", "mean")]

def summarise(names, label):
    names = sorted(names); Dd = R.loc[names]; idx = RL.boot_idx(len(names))
    out = dict(label=label, n_repos=len(names), median_humans=float(Dd.n_humans.median()), median_modules=float(Dd.n_modules.median()),
               median_commits=float(Dd.n_nonmerge_human.median()), n_active_modules=int(Dd.n_act.sum()))
    for key, lab, col, kind in MEAS:
        out[key] = RL.boot_mean(Dd[col].astype(float).values, idx) if kind == "mean" else RL.boot_ratio(Dd[col[0]].values, Dd[col[1]].values, idx)
    return out

POPS = collections.OrderedDict()
POPS["integrated_all"] = ("All integrated", INT)
POPS["humans_le4"] = ("≤ 4 identities", sorted(Ri[Ri.n_humans <= 4].index))
POPS["humans_le6"] = ("≤ 6 identities", sorted(Ri[Ri.n_humans <= 6].index))
POPS["humans_le8"] = ("≤ 8 identities", sorted(Ri[Ri.n_humans <= 8].index))
POPS["top4_ge90"] = ("Top 4 hold ≥ 90% of commits", sorted(Ri[Ri.top4_share_of_all >= 0.9].index))
POPS["linked"] = ("Linked (module edge or remote state)", sorted(Ri[Ri.linked].index))
POPS["backend_only"] = ("Backend-only", sorted(Ri[~Ri.linked].index))
POPS["linked_v1"] = ("Linked, repo-level fields (v1)", sorted(Ri[Ri.linked_v1].index))
POPS["backend_only_v1"] = ("Backend-only, repo-level fields (v1)", sorted(Ri[~Ri.linked_v1].index))
POPS["stars_10_49"] = ("10–49 stars", sorted(Ri[Ri.stargazers_count < 50].index))
POPS["stars_ge50"] = ("≥ 50 stars", sorted(Ri[Ri.stargazers_count >= 50].index))
POPS["owner_org"] = ("Organisation-owned", sorted(Ri[Ri.owner_type == "Organization"].index))
POPS["owner_user"] = ("User-owned", sorted(Ri[Ri.owner_type == "User"].index))
POPS["excl_keyword"] = ("Excluding keyword-flagged", sorted(Ri[~Ri.keyword_flag].index))
POPS["screen_retained"] = ("Screened connected deployments", sorted(Ri[Ri.screen_flag == False].index))
POPS["screen_flagged"] = ("Screen-flagged (not connected or educational)", sorted(Ri[Ri.screen_flag == True].index))
POPS["screen_retained_le6"] = ("Screened connected deployments, ≤ 6 identities", sorted(Ri[(Ri.screen_flag == False) & (Ri.n_humans <= 6)].index))

# audit (needs labels) ---------------------------------------------------------------------------
AU = json.load(open(D("audit_llm_raw.json"))); keys = ["connected_deployment", "educational_demo", "environment_duplicate", "primary_type"]
rows = []
for i, (fn, grp) in enumerate(AU["names"]):
    v = {}
    for k in keys:
        vals = [AU["pass1"][i][k], AU["pass2"][i][k], AU["pass3"][i][k]]; c = collections.Counter(vals).most_common()
        v[k] = c[0][0] if c[0][1] >= 2 else AU["pass3"][i][k]
    rows.append(dict(full_name=fn, audit_group=grp, stratum=R.loc[fn, "stratum"], **v,
                     agree_all3=all(len({AU["pass1"][i][k], AU["pass2"][i][k], AU["pass3"][i][k]}) == 1 for k in keys),
                     reason_pass3=AU["pass3"][i]["reason"], screen_flag=R.loc[fn, "screen_flag"] if fn in INT else np.nan))
AUD = pd.DataFrame(rows); AUD["is_integrated"] = AUD.stratum == "integrated"
AUD["misclassified"] = np.where(AUD.is_integrated, ~AUD.connected_deployment.astype(bool), AUD.connected_deployment.astype(bool))
AUD["flag_exclude"] = AUD.is_integrated & ((~AUD.connected_deployment.astype(bool)) | AUD.educational_demo.astype(bool))
AUD.to_csv(O("rubric_audit_40.csv"), index=False)
POPS["excl_audit_flagged"] = ("Excluding audit-flagged (of 20 audited)", sorted(set(INT) - set(AUD[AUD.flag_exclude].full_name)))

SUM = {k: summarise(v, k) for k, (lab, v) in POPS.items()}

# ------------------------------------------------------------------ STC null + timing
X = pd.read_json(D("stc_null.jsonl"), lines=True).set_index("full_name").loc[INT]
assert np.nanmax(np.abs(X.main_stc.astype(float) - R.loc[INT, "stc"].astype(float))) < 1e-9
R = R.join(X.add_prefix("stcx_"), how="left"); Ri = R.loc[INT]
idx = RL.boot_idx(252)
stc = {}
for nm_, col in [("observed", "stcx_main_stc"), ("null_mean", "stcx_main_null_mean"), ("prior_dep", "stcx_prior_dep_stc"),
                 ("prior_dep_plus_struct", "stcx_prior_dep_plus_struct_stc"), ("prior_dep_null_mean", "stcx_prior_dep_null_mean")]:
    stc[nm_] = RL.boot_mean(Ri[col].astype(float).values, idx)
Ri = Ri.assign(stc_obs_minus_null=Ri.stcx_main_stc - Ri.stcx_main_null_mean,
               below=(Ri.stcx_main_stc < Ri.stcx_main_null_p025).astype(float).where(Ri.stcx_main_stc.notna()),
               above=(Ri.stcx_main_stc > Ri.stcx_main_null_p975).astype(float).where(Ri.stcx_main_stc.notna()),
               prior_minus_main=Ri.stcx_prior_dep_stc - Ri.stcx_main_stc)
stc["obs_minus_null"] = RL.boot_mean(Ri.stc_obs_minus_null.values, idx)
stc["share_below_null_95"] = RL.boot_mean(Ri.below.values, idx)
stc["share_above_null_95"] = RL.boot_mean(Ri.above.values, idx)
stc["prior_minus_main"] = RL.boot_mean(Ri.prior_minus_main.values, idx)
stc["pooled_observed"] = RL.boot_ratio(Ri.stcx_main_ca.fillna(0).values, Ri.stcx_main_cr.fillna(0).values, idx)
stc["pooled_null"] = RL.boot_ratio(Ri.stcx_main_null_ca_mean.fillna(0).values, Ri.stcx_main_null_cr_mean.fillna(0).values, idx)
stc["prior_dep_n_cr_ratio"] = float(Ri.stcx_prior_dep_cr.sum() / Ri.stcx_main_cr.sum())
for p_ in ["humans_le6", "screen_retained"]:
    nm2 = [n for n in POPS[p_][1]]; ii = RL.boot_idx(len(nm2)); Dd = Ri.loc[nm2]
    stc[f"{p_}_observed"] = RL.boot_mean(Dd.stcx_main_stc.astype(float).values, ii)
    stc[f"{p_}_null_mean"] = RL.boot_mean(Dd.stcx_main_null_mean.astype(float).values, ii)

# ------------------------------------------------------------------ course-like windows
CM = WN.load([D("commits_integrated.csv.gz")])
Wg = WN.run(CM, "greedy"); Wf = WN.run(CM, "first")
Wg.to_csv(O("course_windows_greedy.csv"), index=False); Wf.to_csv(O("course_windows_first.csv"), index=False)
def wsum(W, label):
    reps = sorted(W.full_name.unique()); ii = RL.boot_idx(len(reps)); g = W.groupby("full_name")
    def cl(col, sub=None):
        Ww = W if sub is None else W[sub]
        s = Ww.groupby("full_name")[col].agg(["sum", "count"]).reindex(reps).fillna(0)
        ok = Ww[col].notna()
        s2 = Ww[ok].groupby("full_name")[col].agg(["sum", "count"]).reindex(reps).fillna(0)
        return RL.boot_ratio(s2["sum"].values, s2["count"].values, ii)
    out = dict(label=label, n_windows=len(W), n_repos=len(reps), n_windows_ge4=int((W.n_active >= 4).sum()),
               median_commits=float(W.n_commits.median()), median_active=float(W.n_active.median()),
               median_modules_touched=float(W.n_modules_touched.median()), median_window_active_modules=float(W.n_window_active_modules.median()))
    for c in ["top4_1", "top4_2", "top4_3", "top4_4", "top1_gt50", "owner_share_median", "share_modules_own50", "cross_module_commit_share",
              "distinct_owner", "share_people_owning", "outside_share", "fully_outside_share"]:
        out[c] = cl(c)
    out["own50_pooled"] = RL.boot_ratio(W.groupby("full_name").n_act_own50.sum().reindex(reps).values,
                                        W.groupby("full_name").n_window_active_modules.sum().reindex(reps).values, ii)
    W4 = W[W.n_active >= 4]
    if len(W4):
        reps4 = sorted(W4.full_name.unique()); i4 = RL.boot_idx(len(reps4))
        for c in ["top4_1", "top4_2", "top4_3", "top4_4"]:
            s = W4.groupby("full_name")[c].agg(["sum", "count"]).reindex(reps4)
            out[c + "_ge4"] = RL.boot_ratio(s["sum"].values, s["count"].values, i4)
        out["n_repos_ge4"] = len(reps4)
    return out
WS = {"greedy": wsum(Wg, "Greedy (most commits)"), "first": wsum(Wf, "Chronological first-fit")}
for sub_lab, cond in [("screen_retained", lambda W: W.full_name.map(R.screen_flag) == False)]:
    Wsub = Wg[cond(Wg)]
    if len(Wsub): WS["greedy_" + sub_lab] = wsum(Wsub, "Greedy, screened connected deployments")

# ------------------------------------------------------------------ lines weighting (120)
def loadres(f):
    rr = {}
    for l in open(D(f), encoding="utf-8"):
        x = json.loads(l); rr[x["repo"]["full_name"]] = x["repo"]
    return pd.DataFrame(rr.values()).set_index("full_name")
LN = loadres("results_lines120.jsonl"); CS = loadres("results_commits_sub120.jsonl"); n120 = sorted(LN.index); i120 = RL.boot_idx(len(n120))
sub60 = [l.strip() for l in open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "lines_subsample.txt")) if l.strip()]
LINES = []
for col, lab in [("median_module_top_share", "Module top share (repo mean of medians)"), ("share_modules_owner_ge50", "Active modules with owner ≥ 50% (repo mean)"),
                 ("cross_module_commit_share", "Cross-module commit share"), ("top4_share_1", "Top-4 normalised share, rank 1"),
                 ("top1_dominates_top4", "Top contributor holds > 50% of top-4")]:
    x0 = CS.loc[n120, col].astype(float).values; x1 = LN.loc[n120, col].astype(float).values
    LINES.append(dict(measure=lab, commits=RL.boot_mean(x0, i120), lines=RL.boot_mean(x1, i120), diff=RL.boot_mean(x1 - x0, i120)))

# ------------------------------------------------------------------ PR validation
pv = pd.read_json(D("pr_validation.jsonl"), lines=True); pc = pv[pv.api_complete == True].copy()
pc["precision"] = pc.n_both / pc.n_detected.replace(0, np.nan); pc["recall"] = pc.n_both / pc.api_total.replace(0, np.nan)
PRV = dict(n_repos=len(pv), n_complete=len(pc), tp=int(pc.n_both.sum()), fp=int(pc.n_detected_not_api.sum()), fn=int(pc.n_api_not_detected.sum()),
           median_precision=float(pc.precision.median()), median_recall=float(pc.recall.median()),
           n_recall_lt_050=int((pc.recall < 0.5).sum()), n_precision_lt_050=int((pc.precision < 0.5).sum()),
           spearman_counts_all30=float(pv[["n_detected", "api_total"]].corr("spearman").iloc[0, 1]))
PRV["pooled_precision"] = PRV["tp"] / (PRV["tp"] + PRV["fp"]); PRV["pooled_recall"] = PRV["tp"] / (PRV["tp"] + PRV["fn"])
pc.to_csv(O("pr_validation_30.csv"), index=False)

# ------------------------------------------------------------------ missingness
S1 = pd.read_csv(D("stage1_summary_public.csv")); miss = set(S1[S1.stage1_status != "ok"].full_name)
Cc = C.reset_index(); Cc["missing"] = Cc.full_name.isin(miss); Cc["created_year"] = pd.to_datetime(Cc.created_at).dt.year; Cc["size_mb"] = Cc["size"] / 1024
from scipy import stats
MISS = []
for col in ["stargazers_count", "size_mb", "created_year", "forks_count"]:
    x0 = Cc[Cc.missing][col]; x1 = Cc[~Cc.missing][col]
    MISS.append(dict(variable=col, missing_n=len(x0), missing_median=float(x0.median()), missing_iqr=(float(x0.quantile(.25)), float(x0.quantile(.75))),
                     cloned_n=len(x1), cloned_median=float(x1.median()), cloned_iqr=(float(x1.quantile(.25)), float(x1.quantile(.75))),
                     mann_whitney_p=float(stats.mannwhitneyu(x0, x1).pvalue)))
MISSLIST = Cc[Cc.missing][["full_name", "stargazers_count", "size_mb", "created_year"]].assign(
    reason=lambda d: d.full_name.map(S1.set_index("full_name").stage1_status).map(lambda s: "size > 1 GB" if "1GB" in s else "Windows path-length limit"))
MISSLIST.to_csv(O("missing_repos_16.csv"), index=False)

# ------------------------------------------------------------------ reproduction check
REPRO = {}
if os.path.exists(D("results_main.jsonl")) and os.path.exists(D("results_main_repro.jsonl")):
    orig = {json.loads(l)["repo"]["full_name"]: json.loads(l)["repo"] for l in open(D("results_main.jsonl"), encoding="utf-8")}
    rep = {json.loads(l)["repo"]["full_name"]: json.loads(l)["repo"] for l in open(D("results_main_repro.jsonl"), encoding="utf-8")}
    cols = ["n_nonmerge_human", "n_humans", "n_modules", "n_modules_active5", "median_module_top_share", "share_modules_owner_ge50",
            "cross_module_commit_share", "cross_module_pr_share", "stc", "squash_share", "has_codeowners", "p_strong_given_edge", "top4_share_1", "stratum", "truck_factor"]
    def same(x, y):
        if isinstance(x, float) and isinstance(y, float): return (np.isnan(x) and np.isnan(y)) or abs(x - y) < 1e-9
        return x == y
    diff = {fn: [c for c in cols if not same(rep[fn].get(c), orig[fn].get(c))] for fn in rep}
    REPRO = dict(n=len(rep), n_exact=sum(1 for v in diff.values() if not v), differing={k: v for k, v in diff.items() if v},
                 n_commit_diff={k: rep[k]["n_nonmerge_human"] - orig[k]["n_nonmerge_human"] for k, v in diff.items() if v})

# ------------------------------------------------------------------ denominators
DEN = [("Integrated repositories", 252, "all measures defined for every repository (cross-module commit share, PR commit share, CODEOWNERS, top-4 window)"),
       ("≥ 1 active module (≥ 5 human commits)", int((Ri.n_modules_active5 >= 1).sum()), "module top share, owner ≥ 50% (repo mean), truck factor, top-owner module share, Gini"),
       ("≥ 2 active modules (≥ 1 active pair)", int((Ri.n_modules_active5 >= 2).sum()), "share of strongly coupled pairs; repository-level edge/remote-state fields"),
       ("≥ 1 coordination requirement", int(Ri.stc.notna().sum()), "STC"),
       ("≥ 1 cross-dependency requirement", int(Ri.stc_crossdep_only.notna().sum()), "STC restricted to cross-module dependencies"),
       ("≥ 1 active referenced pair and ≥ 1 active unreferenced pair", int(Ri.edge_diff.notna().sum()), "referenced vs unreferenced strong co-change"),
       ("≥ 1 detected PR touching a module", int(Ri.cross_module_pr_share.notna().sum()), "cross-module PR share"),
       ("≥ 1 detected PR", int(Ri.squash_share.notna().sum()), "squash share"),
       ("CODEOWNERS present", int(Ri.has_codeowners.sum()), "CODEOWNERS module-path rules (numerator; share reported over 252)"),
       ("Active modules (pooled)", int(Ri.n_act.sum()), "pooled module-level owner ≥ 50%"),
       ("Active modules with exact 50% top share", int(Ri.n_tie50.sum()), "tie handling: counted as owner ≥ 50%"),
       ("Linked (per-module edge or remote state)", int(Ri.linked.sum()), "stratum sensitivity"),
       ("Backend-only (per-module fields)", int((~Ri.linked).sum()), "stratum sensitivity"),
       ("Backend-only (v1 repo-level fields; < 2 active modules counted as unlinked)", int((~Ri.linked_v1).sum()), "as quoted in round 1"),
       ("Integrated with GitHub size ≤ 25,000 KB", int((C.loc[INT, "size"] <= 25000).sum()), "frame of the lines-changed subsamples"),
       ("Lines subsample (round 1, seed 7)", 60, "lines weighting, round 1"),
       ("Lines subsample (revision: round-1 60 + 60, seed 20261111)", len(n120), "lines weighting, revision")]
NUM["denominators"] = [dict(set=s, n=n, used_for=u) for s, n, u in DEN]

# ------------------------------------------------------------------ calibration v2
def dir_mom(X):
    X = np.asarray(X, float); m = X.mean(0); v = X.var(0, ddof=1)
    s = np.median([(m[k] * (1 - m[k]) / v[k]) - 1 for k in range(X.shape[1]) if v[k] > 0]); return (m * s).tolist(), float(s)
def beta_mom(x):
    x = np.clip(np.asarray(pd.Series(x).dropna(), float), 1e-4, 1 - 1e-4); m, v = x.mean(), x.var(ddof=1); k = m * (1 - m) / v - 1
    return dict(a=float(m * k), b=float((1 - m) * k), mean=float(m), var=float(v), n=int(len(x)))
def q(x):
    x = np.asarray(pd.Series(x).dropna(), float); return {f"q{int(p*100):02d}": float(np.quantile(x, p)) for p in (.05, .1, .25, .5, .75, .9, .95)} | dict(mean=float(x.mean()), n=int(len(x)))
def calib_block(T, xm, desc):
    T = np.asarray(T, float); a_, s_ = dir_mom(T)
    return dict(description=desc, n=int(len(T)), per_unit=T.round(5).tolist(), mean=T.mean(0).round(5).tolist(),
                dirichlet_mom=dict(alpha=a_, concentration=s_), top1_gt50=float((T[:, 0] > 0.5).mean()),
                cross_module_commit_share=dict(per_unit=np.round(np.asarray(xm, float), 5).tolist(), beta_mom=beta_mom(xm), quantiles=q(xm)))
g4 = Ri[Ri.n_humans >= 4]; st = Ri[(Ri.n_humans >= 4) & (Ri.n_humans <= 6)]; w4 = Wg[Wg.n_active >= 4]
T4 = ["top4_share_1", "top4_share_2", "top4_share_3", "top4_share_4"]
CAL = dict(description="Calibration distributions v2 from Study 2 (public professional/open-source Terraform repositories on GitHub; not student data). "
                       "Top-4 normalised shares = commit counts of the four most active human identities divided by their sum, sorted. No zero padding: only units with >= 4 identities.",
           generated_by="revision_analysis.py", bootstrap=dict(B=RL.B, seed=RL.SEED),
           top4_shares_integrated_ge4=calib_block(g4[T4].values, g4.cross_module_commit_share.values, "Integrated repositories with >= 4 human identities (whole history)."),
           top4_shares_smallteam=calib_block(st[T4].values, st.cross_module_commit_share.values, "Integrated repositories with 4-6 human identities (whole history)."),
           top4_shares_windows=calib_block(w4[["top4_1", "top4_2", "top4_3", "top4_4"]].values, w4.cross_module_commit_share.values,
                                          "Course-like 91-day windows (greedy rule) with 4-5 active identities; per_unit = window (at most 2 per repository)."),
           top4_shares_screened_ge4=calib_block(Ri[(Ri.n_humans >= 4) & (Ri.screen_flag == False)][T4].values,
                                                Ri[(Ri.n_humans >= 4) & (Ri.screen_flag == False)].cross_module_commit_share.values,
                                                "Screened connected deployments with >= 4 identities (automated rubric screen)."))
json.dump(CAL, open(O("calibration_v2.json"), "w"), indent=1)

# ------------------------------------------------------------------ write per-repo v2 + numbers
keep_cols = ["stratum", "linked", "linked_v1", "owner_type", "keyword_flag", "keyword_hits", "screen_connected_deployment", "screen_educational_demo",
             "screen_environment_duplicate", "screen_primary_type", "screen_flag", "n_act", "n_own50", "n_own50s", "n_tie50", "edge_diff"] + \
            [c for c in R.columns if c.startswith("stcx_")]
R[keep_cols].to_csv(O("per_repo_revision_fields.csv"))
def ser(o):
    if isinstance(o, dict): return {k: ser(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)): return [ser(v) for v in o]
    if isinstance(o, (np.floating, float)): return None if np.isnan(o) else round(float(o), 6)
    if isinstance(o, (np.integer,)): return int(o)
    return o
NUM.update(populations=SUM, windows=WS, stc=stc, lines=LINES, pr_validation=PRV, missingness=MISS, reproduction=REPRO,
           audit=dict(), keyword_flagged=sorted(Ri[Ri.keyword_flag].index.tolist()))
def wil(k, n): lo, hi = proportion_confint(k, n, method="wilson"); return (k / n, lo, hi, n)
AI = AUD[AUD.is_integrated]
NUM["audit"] = dict(
    integrated20_not_connected=wil(int((~AI.connected_deployment.astype(bool)).sum()), len(AI)),
    integrated20_flag_exclude=wil(int(AI.flag_exclude.sum()), len(AI)),
    integrated20_educational=wil(int(AI.educational_demo.astype(bool).sum()), len(AI)),
    integrated20_env_duplicate=wil(int(AI.environment_duplicate.astype(bool).sum()), len(AI)),
    linked10_not_connected=wil(int((~AI[AI.audit_group == "integrated_linked"].connected_deployment.astype(bool)).sum()), 10),
    backend10_not_connected=wil(int((~AI[AI.audit_group == "integrated_backend_only"].connected_deployment.astype(bool)).sum()), 10),
    others20_connected=wil(int(AUD[~AUD.is_integrated].connected_deployment.astype(bool).sum()), 20),
    all40_misclassified=wil(int(AUD.misclassified.sum()), 40),
    weighted_integrated_not_connected=float((225 * (~AI[AI.audit_group == "integrated_linked"].connected_deployment.astype(bool)).mean()
                                             + 27 * (~AI[AI.audit_group == "integrated_backend_only"].connected_deployment.astype(bool)).mean()) / 252),
    pass_agreement_all_keys=float(AUD.agree_all3.mean()),
    screen_vs_audit_agreement=float((AI.flag_exclude == AI.screen_flag.astype(bool)).mean()),
    screen_flagged=int((Ri.screen_flag == True).sum()), screen_educational=int((Ri.screen_educational_demo == True).sum()),
    screen_not_connected=int((Ri.screen_connected_deployment == False).sum()), screen_env_dup=int((Ri.screen_environment_duplicate == True).sum()),
    screen_primary=Ri.screen_primary_type.value_counts().to_dict())
json.dump(ser(NUM), open(O("revision_numbers.json"), "w"), indent=1, ensure_ascii=False)

# ------------------------------------------------------------------ markdown tables
def esc(s): return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "\\|")
def f3(t, d=2):
    if t is None or t[0] is None or (isinstance(t[0], float) and np.isnan(t[0])): return "n/a"
    s = f"{t[0]:.{d}f} [{t[1]:.{d}f}, {t[2]:.{d}f}]" if len(t) > 2 and t[1] is not None and not np.isnan(t[1]) else f"{t[0]:.{d}f}"
    return s + (f" (n={t[3]})" if len(t) > 3 else "")
def table(cols, header, rows):
    L = ["| " + " | ".join(esc(h) for h in header) + " |", "|" + "---|" * len(header)]
    L += ["| " + " | ".join(esc(c) for c in r) + " |" for r in rows]; return L
def pop_table(keys):
    hdr = ["Measure"] + [POPS[k][0] for k in keys]
    rows = [["Repositories"] + [str(SUM[k]["n_repos"]) for k in keys],
            ["Median human identities"] + [f"{SUM[k]['median_humans']:g}" for k in keys],
            ["Median module directories"] + [f"{SUM[k]['median_modules']:g}" for k in keys],
            ["Median non-merge human commits"] + [f"{SUM[k]['median_commits']:g}" for k in keys],
            ["Active modules (pooled)"] + [str(SUM[k]["n_active_modules"]) for k in keys]]
    for key, lab, col, kind in MEAS: rows.append([lab] + [f3(SUM[k][key]) for k in keys])
    return table(None, hdr, rows)
L = ["# Study 2 revision tables", "",
     f"All intervals: percentile bootstrap 95% CIs from ONE shared resampling of repositories per population (B = {RL.B}, numpy default_rng seed {RL.SEED}); "
     "pooled module-level ratios resample repositories as clusters. Cells: estimate [95% CI] (n = repositories with the measure defined, or modules for pooled ratios). "
     "Owner ≥ 50% counts exact 50% ties as owned; the 'ties excluded' rows require more than 50%.", ""]
L += ["## Table R1. Denominators", ""] + table(None, ["Set", "n", "Used for"], [[s, str(n), u] for s, n, u in DEN]) + [""]
L += ["## Table R2. Small-team strata within the integrated stratum", ""] + pop_table(["integrated_all", "humans_le4", "humans_le6", "humans_le8", "top4_ge90"]) + [""]
L += ["## Table R3. Stratum sensitivity: composition evidence, stars and owner type", "",
      "Linked = at least one local-path module call between module directories or a terraform_remote_state source in any module (per-module fields). "
      "The v1 columns reproduce the round-1 split, which used repository-level fields that are only filled for repositories with ≥ 2 active modules (32 repositories with links but fewer than 2 active modules were counted as backend-only, giving 59).", ""]
L += pop_table(["linked", "backend_only", "linked_v1", "backend_only_v1"]) + [""] + pop_table(["stars_10_49", "stars_ge50", "owner_org", "owner_user"]) + [""]
A_ = NUM["audit"]
L += ["## Table R4. Rubric audit (40 repositories) and exclusion sensitivity", "",
      "Audit: stratified random sample (seed 20261111): 10 linked + 10 backend-only integrated repositories, 11 registry, 5 sample, 4 uncomposed. "
      "Evidence at the pinned SHA (README, tree summary, module directories with composition fields). Three automated rubric passes (two reasoning-model passes, one adjudicator pass); "
      "majority label per question. Proportions with Wilson 95% CIs.", ""]
arows = [["Integrated: not a connected deployment", A_["integrated20_not_connected"]], ["Integrated: flagged (not connected, or educational/demo)", A_["integrated20_flag_exclude"]],
         ["Integrated: educational/demo", A_["integrated20_educational"]], ["Integrated: environment duplicate", A_["integrated20_env_duplicate"]],
         ["Linked integrated: not connected", A_["linked10_not_connected"]], ["Backend-only integrated: not connected", A_["backend10_not_connected"]],
         ["Other strata: actually a connected deployment", A_["others20_connected"]], ["All 40: misclassified", A_["all40_misclassified"]]]
L += table(None, ["Audit quantity", "Proportion [Wilson 95% CI] (n)"], [[r[0], f"{r[1][0]:.2f} [{r[1][1]:.2f}, {r[1][2]:.2f}] (n={r[1][3]})"] for r in arows])
L += ["", f"Stratum-weighted (225 linked, 27 backend-only) share of integrated repositories that are not connected deployments: {A_['weighted_integrated_not_connected']:.2f}. "
      f"All three passes agreed on all four labels for {A_['pass_agreement_all_keys']:.0%} of the 40. "
      f"A single-pass LLM screen of all 252 integrated repositories (shorter evidence) flagged {A_['screen_flagged']} (not connected: {A_['screen_not_connected']}; educational/demo: {A_['screen_educational']}; environment duplicate: {A_['screen_env_dup']}); "
      f"it agreed with the audit flag on {A_['screen_vs_audit_agreement']:.0%} of the 20 audited integrated repositories. "
      f"Keyword screen (name, description, topics; course, tutorial, workshop, training, lab, assignment, homework, university, student, bootcamp, example, demo): {len(NUM['keyword_flagged'])} integrated repositories flagged ({', '.join(NUM['keyword_flagged'])}).", ""]
L += pop_table(["integrated_all", "excl_audit_flagged", "excl_keyword", "screen_retained", "screen_flagged", "screen_retained_le6"]) + [""]
def wrow(lab, key, d=2): return [lab] + [f3(WS[k][key], d) if key in WS[k] else "n/a" for k in WS]
L += ["## Table R5. Course-like 91-day windows", "",
      "Windows in integrated repositories with 3–5 active identities, ≥ 2 modules touched and ≥ 30 module-touching commits; non-overlapping, at most 2 per repository (selection rules in windows.py). "
      "CIs: cluster bootstrap over repositories (window means within resampled repositories).", ""]
hdr = ["Measure"] + [WS[k]["label"] for k in WS]
rows = [["Windows / repositories"] + [f"{WS[k]['n_windows']} / {WS[k]['n_repos']}" for k in WS],
        ["Windows with 4–5 active identities / repositories"] + [f"{WS[k]['n_windows_ge4']} / {WS[k].get('n_repos_ge4', 0)}" for k in WS],
        ["Median commits; active identities; modules touched; window-active modules (≥ 3 commits)"] + [f"{WS[k]['median_commits']:g}; {WS[k]['median_active']:g}; {WS[k]['median_modules_touched']:g}; {WS[k]['median_window_active_modules']:g}" for k in WS]]
for lab, key in [("Top-4 share 1 (all windows; 3-person windows padded with 0)", "top4_1"), ("Top-4 share 2", "top4_2"), ("Top-4 share 3", "top4_3"), ("Top-4 share 4", "top4_4"),
                 ("Top-4 share 1 (windows with ≥ 4 active)", "top4_1_ge4"), ("Top-4 share 2 (≥ 4 active)", "top4_2_ge4"), ("Top-4 share 3 (≥ 4 active)", "top4_3_ge4"), ("Top-4 share 4 (≥ 4 active)", "top4_4_ge4"),
                 ("Top contributor > 50% of window", "top1_gt50"), ("Owner share (median over window-active modules)", "owner_share_median"),
                 ("Window-active modules with owner ≥ 50% (window mean)", "share_modules_own50"), ("Window-active modules with owner ≥ 50% (pooled)", "own50_pooled"),
                 ("Cross-module commit share", "cross_module_commit_share"), ("Every active person owns a distinct module", "distinct_owner"),
                 ("Active persons owning ≥ 1 window-active module", "share_people_owning"), ("Commits touching a module the author does not own", "outside_share"),
                 ("Commits touching only modules the author does not own", "fully_outside_share")]:
    rows.append(wrow(lab, key))
L += table(None, hdr, rows) + [""]
S_ = NUM["stc"]
L += ["## Table R6. Socio-technical congruence: permutation null and dependency timing", "",
      "Null: within each 90-day window, developer labels permuted among the window's commits (1,000 permutations per repository; preserves each developer's commit count per window). "
      "Prior-window variant: dependencies are co-change pairs (support ≥ 2) observed in earlier windows only.", ""]
L += table(None, ["Quantity", "Estimate [95% CI] (n)"], [
    ["Observed STC (repo mean)", f3(S_["observed"])], ["Null STC (repo mean of permutation means)", f3(S_["null_mean"])],
    ["Observed minus null", f3(S_["obs_minus_null"])], ["Repositories below the null 2.5th percentile", f3(S_["share_below_null_95"])],
    ["Repositories above the null 97.5th percentile", f3(S_["share_above_null_95"])],
    ["Pooled observed (met / required pairs)", f3(S_["pooled_observed"])], ["Pooled null", f3(S_["pooled_null"])],
    ["Prior-window dependencies only", f3(S_["prior_dep"])], ["Prior-window dependencies + HEAD structural references", f3(S_["prior_dep_plus_struct"])],
    ["Null, prior-window dependencies", f3(S_["prior_dep_null_mean"])], ["Prior-window minus main (paired)", f3(S_["prior_minus_main"])],
    ["Coordination requirements, prior-window / main", f"{S_['prior_dep_n_cr_ratio']:.2f}"],
    ["≤ 6 identities: observed", f3(S_["humans_le6_observed"])], ["≤ 6 identities: null", f3(S_["humans_le6_null_mean"])],
    ["Screened connected deployments: observed", f3(S_["screen_retained_observed"])], ["Screened connected deployments: null", f3(S_["screen_retained_null_mean"])]]) + [""]
L += ["## Table R7. Lines-changed weighting (120 integrated repositories, GitHub size ≤ 25,000 KB)", "",
      "Round-1 subsample (60, seed 7) plus 60 further repositories drawn from the remaining 142 eligible (seed 20261111); full clones, git log --numstat at the pinned SHA.", ""]
L += table(None, ["Measure", "Commit weighting", "Lines weighting", "Difference (lines − commits)"], [[r["measure"], f3(r["commits"]), f3(r["lines"]), f3(r["diff"])] for r in LINES]) + [""]
P_ = PRV
L += ["## Table R8. Validation of message-based PR detection (30 random integrated repositories)", "",
      "Reference: GitHub search API, merged PRs into the default branch merged on or before the pinned commit time. Number-level comparison where the reference list was complete (≤ 300 PRs).", ""]
L += table(None, ["Quantity", "Value"], [["Repositories (complete reference list)", f"{P_['n_repos']} ({P_['n_complete']})"],
    ["Matched / detected-only / API-only PR numbers", f"{P_['tp']} / {P_['fp']} / {P_['fn']}"],
    ["Pooled precision; recall", f"{P_['pooled_precision']:.2f}; {P_['pooled_recall']:.2f}"],
    ["Median per-repository precision; recall", f"{P_['median_precision']:.2f}; {P_['median_recall']:.2f}"],
    ["Repositories with recall < 0.5; precision < 0.5", f"{P_['n_recall_lt_050']}; {P_['n_precision_lt_050']}"],
    ["Spearman correlation of counts (all 30)", f"{P_['spearman_counts_all30']:.2f}"]]) + [""]
L += ["## Table R9. Missingness: 16 candidates without extracted history vs 2,749 with", ""]
L += table(None, ["Variable", "Not cloned: median [IQR] (n)", "Cloned: median [IQR] (n)", "Mann–Whitney p"],
           [[m["variable"], f"{m['missing_median']:.4g} [{m['missing_iqr'][0]:.4g}, {m['missing_iqr'][1]:.4g}] ({m['missing_n']})",
             f"{m['cloned_median']:.4g} [{m['cloned_iqr'][0]:.4g}, {m['cloned_iqr'][1]:.4g}] ({m['cloned_n']})", f"{m['mann_whitney_p']:.3f}"] for m in MISS]) + [""]
L += table(None, ["Repository", "Stars", "Size (MB)", "Created", "Reason"], [[r.full_name, str(r.stargazers_count), f"{r.size_mb:.1f}", str(r.created_year), r.reason] for r in MISSLIST.itertuples()]) + [""]
if REPRO:
    L += ["## Table R10. Reproduction check", "", f"run_variant.py (main) re-run on the {REPRO['n']} integrated repositories rebuilt by reproduce.py at the pinned SHAs: "
          f"{REPRO['n_exact']} identical on all 15 compared fields; differing repositories and their extra commits at the pinned SHA: "
          + "; ".join(f"{k} (+{v})" for k, v in REPRO["n_commit_diff"].items()) + ".", ""]
L += ["## Table S-A. Rubric audit labels (majority of three passes)", ""]
L += table(None, ["Repository", "Audit group", "Connected deployment", "Educational/demo", "Environment duplicate", "Primary type", "Screen flag"],
           [[r.full_name, r.audit_group, str(bool(r.connected_deployment)), str(bool(r.educational_demo)), str(bool(r.environment_duplicate)), r.primary_type,
             "" if not r.is_integrated else str(bool(r.screen_flag))] for r in AUD.itertuples()]) + [""]
TXT = "\n".join(L)
bad = [ln for ln in TXT.splitlines() if not ln.startswith("|") and re.search(r"[<>]|&(?!amp;|lt;|gt;)", ln)]
assert not bad, bad[:3]
open(O("tables_study2_v2.md"), "w", encoding="utf-8").write(TXT)

# ------------------------------------------------------------------ figure
try:
    import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 7, "axes.titlesize": 7, "axes.labelsize": 7, "xtick.labelsize": 6, "ytick.labelsize": 6, "legend.fontsize": 6, "axes.spines.top": False, "axes.spines.right": False})
    fig, axs = plt.subplots(1, 2, figsize=(7.0, 3.1), gridspec_kw=dict(width_ratios=[1.35, 1]))
    groups = [("All integrated\n(252 repos)", SUM["integrated_all"], "repo"), ("≤ 6 identities\n(%d repos)" % SUM["humans_le6"]["n_repos"], SUM["humans_le6"], "repo"),
              ("Screened deploy-\nments (%d repos)" % SUM["screen_retained"]["n_repos"], SUM["screen_retained"], "repo"),
              ("Course-like windows\n(%d in %d repos)" % (WS["greedy"]["n_windows"], WS["greedy"]["n_repos"]), WS["greedy"], "win")]
    ms = [("Modules with owner ≥ 50%", lambda s, t: s["own50_repo"] if t == "repo" else s["share_modules_own50"], "#1f5f8b", "o"),
          ("Cross-module commit share", lambda s, t: s["xmod_commit"] if t == "repo" else s["cross_module_commit_share"], "#c4622d", "s")]
    ax = axs[0]
    for j, (lab, fget, col, mk) in enumerate(ms):
        for i, (gl, s, t) in enumerate(groups):
            v = fget(s, t); y = i + (j - 0.5) * 0.28
            ax.errorbar(v[0], y, xerr=[[v[0] - v[1]], [v[2] - v[0]]], fmt=mk, color=col, ms=4.5, capsize=2, lw=1, label=lab if i == 0 else None)
    ax.set_yticks(range(len(groups))); ax.set_yticklabels([g[0] for g in groups]); ax.invert_yaxis(); ax.set_xlim(0, 1.02)
    ax.set_xlabel("Share (mean, 95% CI)"); ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.2), ncol=2)
    ax.set_title("Ownership stays high; cross-module work persists", loc="left")
    ax = axs[1]; d_ = Ri[["stcx_main_stc", "stcx_main_null_mean"]].dropna()
    ax.scatter(d_.stcx_main_null_mean, d_.stcx_main_stc, s=7, color="#1f5f8b", alpha=0.55, lw=0)
    ax.plot([0, 1], [0, 1], color="0.5", lw=0.8, ls="--"); ax.set_xlim(-0.02, 1.02); ax.set_ylim(-0.02, 1.02)
    ax.set_xlabel("STC under label permutation (mean)"); ax.set_ylabel("Observed STC")
    ax.set_title("Observed STC is below the null (%d repos)" % len(d_), loc="left")
    ax.text(0.04, 0.95, "above line: more\ncoordination than chance", transform=ax.transAxes, fontsize=6, va="top", color="0.35"); ax.set_aspect("equal")
    for k_, axx in zip("ab", axs): axx.text(-0.02, 1.08, k_, transform=axx.transAxes, fontweight="bold", fontsize=9, ha="right")
    fig.tight_layout(); fig.savefig(O("fig_study2_revision.pdf")); fig.savefig(O("fig_study2_revision.png"), dpi=300)
except Exception as e:
    print("figure skipped:", e)
print("TABLES DONE")
