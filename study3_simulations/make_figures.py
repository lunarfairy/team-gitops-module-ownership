"""Reproduce the five main-text figures and the PPV table of the manuscript.

Inputs (relative to this folder):
  inputs/results_v2_all_cells_recomputed.csv   Study 1 metrics (testbed archive, aggregated)
  inputs/revision_numbers.json                 Study 2 revision numbers (mining archive)
  inputs/calibration_v2.json                   Study 2 calibration export
  results/marks_final_v4.csv                   Study 3 estimator simulations (code/sim_marks_v4.py)
  results/design_v2_results.csv                Study 3 design simulations (code/sim_design_v2.py)
  results/historical_cohort_typeI.csv          analytic two-cohort Type I error
Usage: python make_figures.py  -> figures/*.pdf|png, results/ppv_table.csv
"""
import json, os
import numpy as np, pandas as pd
import matplotlib as mpl
mpl.use("Agg")
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
P = lambda *a: os.path.join(HERE, *a)
os.makedirs(P("figures"), exist_ok=True)
os.makedirs(P("results"), exist_ok=True)
mpl.rcParams.update({"font.size": 8, "axes.labelsize": 8, "axes.titlesize": 8, "legend.fontsize": 7,
                     "xtick.labelsize": 6, "ytick.labelsize": 6, "axes.spines.top": False,
                     "axes.spines.right": False, "legend.frameon": False, "pdf.fonttype": 42, "savefig.dpi": 300})

def letter(ax, s):
    ax.text(-0.18, 1.02, s, transform=ax.transAxes, fontweight="bold", fontsize=9, va="bottom")

def save(fig, name):
    fig.savefig(P("figures", name + ".pdf"), bbox_inches="tight")
    fig.savefig(P("figures", name + ".png"), dpi=300, bbox_inches="tight")
    plt.close(fig)

# ---------------- Study 1 ----------------
m = pd.read_csv(P("inputs", "results_v2_all_cells_recomputed.csv"))
def get(c, s, met):
    r = m[(m.config == c) & (m.scenario == s) & (m.metric == met)]
    return (r.estimate.iloc[0], r.ci_low.iloc[0], r.ci_high.iloc[0]) if len(r) else (np.nan,) * 3

scen = ["baseline", "squash", "spoof", "rebase", "coauthor", "pairpush", "ghost", "hotfix", "freerider",
        "rubberstamp", "combo_mix", "combo_fr_ghostg1_squash"]
slab = ["Honest\nbaseline", "Squash\nmerges", "Spoofed\nauthor", "Rebase,\nrewrite", "Co-author\ntrailers",
        "Honest\npair-push", "Ghost-\nwriting", "Console\nhotfix", "Open\nfree-rider", "Rubber-\nstamp",
        "Combined\nmix", "Covered\nfree-rider"]
confs = ["OWN", "C0", "C1", "C2a", "C2", "C3", "C3p", "C4"]
def grid(metric):
    sub = m[m.metric == metric]
    A = np.full((len(confs), len(scen)), np.nan); H = np.zeros_like(A, bool)
    for i, c in enumerate(confs):
        for j, s in enumerate(scen):
            r = sub[(sub.config == c) & (sub.scenario == s)]
            if len(r):
                A[i, j] = r.estimate.iloc[0]
                H[i, j] = bool(r.mechanism_absent_in_world.fillna(False).iloc[0])
    return A, H
A, H = grid("attribution_accuracy"); B, _ = grid("share_mae")
fig, axs = plt.subplots(2, 1, figsize=(6.6, 5.6), gridspec_kw=dict(hspace=0.55))
for ax, M, title, cmap, fmt, vmax, lab in [
        (axs[0], A, "Forge-linked configurations (C3, C3p, C4) lose accuracy mainly where authorship is hidden off-platform", "viridis", "{:.2f}", 1, "Credit-weighted attribution accuracy"),
        (axs[1], B * 100, "Share error is largest for actor-only crediting and under ghost-writing", "magma_r", "{:.1f}", 30, "Contribution-share MAE (pp)")]:
    im = ax.imshow(M, cmap=cmap, vmin=0, vmax=vmax, aspect="auto")
    for i in range(M.shape[0]):
        for j in range(M.shape[1]):
            v = M[i, j]
            if np.isnan(v):
                continue
            rgba = im.cmap(im.norm(v)); lum = 0.299 * rgba[0] + 0.587 * rgba[1] + 0.114 * rgba[2]
            ax.text(j, i, fmt.format(v), ha="center", va="center", fontsize=6, color="white" if lum < 0.5 else "black")
            if H[i, j]:
                ax.add_patch(mpl.patches.Rectangle((j - .5, i - .5), 1, 1, fill=False, hatch="////", edgecolor="grey", lw=0))
    ax.set_yticks(range(len(confs))); ax.set_yticklabels(confs)
    ax.set_xticks(range(len(scen))); ax.set_xticklabels(slab, fontsize=6)
    ax.set_title(title, loc="left", fontsize=7)
    cb = fig.colorbar(im, ax=ax, fraction=0.025, pad=0.01); cb.set_label(lab, fontsize=7); cb.ax.tick_params(labelsize=6)
    ax.axvline(9.5, color="white", lw=1.5)
letter(axs[0], "a"); letter(axs[1], "b")
save(fig, "fig_s1_attribution")

mixes = ["baseline_mix95", "baseline", "baseline_mix70", "baseline_mix55", "baseline_mixcal", "baseline_mixcal3"]
labs = {"baseline_mix95": "own 95%", "baseline": "own 85%", "baseline_mix70": "own 70%", "baseline_mix55": "own 55%",
        "baseline_mixcal": "calibrated", "baseline_mixcal3": "calibrated,\nmostly other"}
offs = {"baseline_mixcal": (-0.03, 0.045), "baseline_mixcal3": (-0.025, 0.0), "baseline_mix95": (0.02, 0.0),
        "baseline": (0.02, 0.0), "baseline_mix70": (0.02, 0), "baseline_mix55": (0.02, -0.045)}
fig, (a1, a2) = plt.subplots(1, 2, figsize=(6.6, 2.9), gridspec_kw=dict(width_ratios=[1, 1.25], wspace=0.65))
for s in mixes:
    x = get("generator", s, "realised_cross_module_commit_share"); y = get("OWN", s, "attribution_accuracy")
    a1.errorbar(x[0], y[0], xerr=[[x[0] - x[1]], [x[2] - x[0]]], yerr=[[y[0] - y[1]], [y[2] - y[0]]], fmt="o", color="#C44E52", ms=4, lw=0.8)
    a1.text(x[0] + offs[s][0], y[0] + offs[s][1], labs[s], fontsize=6, va="center", ha="right" if s == "baseline_mixcal3" else "left")
a1.axhline(1.0, color="#1f77b4", lw=1.2); a1.text(0.0, 1.04, "C2, C3, C3p, C4 (all mixes)", color="#1f77b4", fontsize=6)
for v in (0.27, 0.35):
    a1.axvline(v, color="grey", ls=":", lw=0.8)
a1.text(0.268, 0.08, "Study 2\nwindows", fontsize=6, ha="right", color="grey"); a1.text(0.355, 0.16, "Study 2\nall", fontsize=6, color="grey")
a1.set_xlim(-0.02, 0.42); a1.set_ylim(0, 1.1)
a1.set_xlabel("Realised cross-module commit share"); a1.set_ylabel("Attribution accuracy")
a1.set_title("Owner presumption (OWN) fails as\ncross-module work grows", loc="left")
fl = ["forge_pr05", "forge_pr20", "forge_push05", "forge_push20", "trail_drop05", "trail_delay15", "rerun10_overlap", "rerun15_fail05", "mergequeue"]
fln = ["5% PR records lost", "20% PR records lost", "5% push records lost", "20% push records lost", "5% trail events lost",
       "Trail timing 0-15 min", "10% re-runs, overlap", "15% re-runs, 5% fail", "Merge queue"]
yy = np.arange(len(fl))[::-1]
for k, f in enumerate(fl):
    s = "baseline+" + f
    acc = get("C3", s, "attribution_accuracy"); ff = get("C3", s, "false_flag_rate_clean_events")
    a2.plot([acc[0]], [yy[k] + 0.15], "o", color="#1f77b4", ms=4); a2.hlines(yy[k] + 0.15, acc[1], acc[2], color="#1f77b4", lw=0.8)
    a2.plot([ff[0]], [yy[k] - 0.15], "s", color="#DD8452", ms=4); a2.hlines(yy[k] - 0.15, ff[1], ff[2], color="#DD8452", lw=0.8)
tol = get("C3tol", "baseline+trail_delay15", "attribution_accuracy")
a2.plot([tol[0]], [yy[5] + 0.15], "D", mfc="none", color="#1f77b4", ms=4)
a2.text(tol[0] - 0.02, yy[5] + 0.5, "with 900 s tolerance", fontsize=6, ha="right", color="#1f77b4")
a2.set_yticks(yy); a2.set_yticklabels(fln, fontsize=6); a2.set_xlim(-0.03, 1.05); a2.set_ylim(-0.7, len(fl) - 0.1)
a2.set_xlabel("Rate (C3, honest baseline)")
a2.plot([], [], "o", color="#1f77b4", label="Accuracy"); a2.plot([], [], "s", color="#DD8452", label="False-flag rate, clean events")
a2.legend(fontsize=6, loc="upper left", bbox_to_anchor=(0.02, -0.16), ncol=2)
a2.set_title("Lost records raise flags; timing skew needs a tolerance", loc="left", pad=4)
letter(a1, "a"); letter(a2, "b")
save(fig, "fig_s1_robustness")

# ---------------- Study 2 ----------------
rn = json.load(open(P("inputs", "revision_numbers.json")))
cal = json.load(open(P("inputs", "calibration_v2.json")))
Pp = rn["populations"]; W = rn["windows"]["greedy"]
pops = [("integrated_all", "All multi-module\n(252 repos)"), ("humans_le4", "<=4 identities\n(39)"), ("humans_le6", "<=6 identities\n(67)"),
        ("humans_le8", "<=8 identities\n(88)"), ("screen_retained", "Screened deploy-\nments (95)")]
rows = [(Pp[k]["own50_repo"], Pp[k]["xmod_commit"], lab) for k, lab in pops]
rows.append((W["share_modules_own50"], W["cross_module_commit_share"], "91-day windows\n(136 in 89 repos)"))
fig, (a1, a2) = plt.subplots(1, 2, figsize=(6.6, 3.0), gridspec_kw=dict(width_ratios=[1.25, 1], wspace=0.55))
yy = np.arange(len(rows))[::-1]
for (o, x, lab), y in zip(rows, yy):
    a1.errorbar(o[0], y + 0.13, xerr=[[o[0] - o[1]], [o[2] - o[0]]], fmt="o", color="#1f5f8b", ms=4, lw=0.9, capsize=1.5)
    a1.errorbar(x[0], y - 0.13, xerr=[[x[0] - x[1]], [x[2] - x[0]]], fmt="s", color="#c4622d", ms=4, lw=0.9, capsize=1.5)
a1.set_yticks(yy); a1.set_yticklabels([r[2] for r in rows], fontsize=6); a1.set_xlim(0, 1.02); a1.set_ylim(-0.6, len(rows) - 0.4)
a1.set_xlabel("Repository mean (95% CI)")
a1.errorbar([], [], fmt="o", color="#1f5f8b", label="Active modules with owner >= 50%")
a1.errorbar([], [], fmt="s", color="#c4622d", label="Cross-module commit share")
a1.legend(fontsize=6, loc="upper left", bbox_to_anchor=(-0.05, -0.16))
a1.set_title("Small teams own modules; a quarter to a third\nof commits still cross module boundaries", loc="left")
sets = ["top4_shares_integrated_ge4", "top4_shares_smallteam", "top4_shares_screened_ge4", "top4_shares_windows"]
cols4 = ["#08306b", "#2171b5", "#6baed6", "#c6dbef"]
for i, k in enumerate(sets):
    mu = cal[k]["mean"]; bottom = 0
    for r_ in range(4):
        a2.bar(i, mu[r_], bottom=bottom, color=cols4[r_], width=0.65, edgecolor="white", lw=0.5)
        a2.text(i, bottom + mu[r_] / 2, f"{mu[r_]:.2f}", ha="center", va="center", fontsize=6, color="white" if r_ < 2 else "black")
        bottom += mu[r_]
a2.axhline(0.25, color="grey", ls=":", lw=0.8); a2.text(3.45, 0.25, "equal\nshare", fontsize=6, color="grey", va="center")
a2.set_xticks(range(4)); a2.set_xticklabels([">=4 ids\n(232)", "4-6 ids\n(47)", "Screen\n(87)", "Window\n(96)"], fontsize=6)
a2.set_ylim(0, 1.0); a2.set_xlim(-0.5, 4.2)
a2.set_ylabel("Mean normalised top-4 share\n(rank 1 at bottom)")
a2.set_title("One contributor holds over half of\ntop-four commits in every calibration set", loc="left")
letter(a1, "a"); letter(a2, "b")
save(fig, "fig_s2_ownership")

# ---------------- Study 3: marks ----------------
r3 = pd.read_csv(P("results", "marks_final_v4.csv"))
g1 = r3[r3.grid == "G1"]
nov = g1[g1.estimator.isin(["equal", "peer", "git", "fused"])].drop_duplicates(["estimator", "scenario"])
pol = g1[~g1.estimator.isin(["equal", "peer", "git", "fused"])]
base = pol[(pol.viva_rho == 0) & (pol.viva_p_coach == 0) & pol.viva_bias_frac.isna() & pol.viva_n_exam.isna()]
b0 = base[base.viva_shrink == 0]
pols = [("team_on_git_flag", "Team viva, replace", "#1f77b4", "o"), ("team_on_git_flag_blend", "Team viva, blend", "#2ca02c", "s"),
        ("student_on_flag", "Student viva, replace", "#9467bd", "^"), ("universal", "Universal viva, replace", "#8c564b", "D")]
fig, axs = plt.subplots(1, 3, figsize=(6.8, 2.6), gridspec_kw=dict(wspace=0.45))
specs = [("empirical_windows", "mae_pp", "MAE of shares (pp)", "Replacing estimates with a noisy viva\nloses to repository shares alone"),
         ("free_rider", "fr_sens", "Free-rider sensitivity", "Blending loses the least sensitivity\nas viva quality falls"),
         ("empirical_windows", "fr_fpr", "False-flag rate, contributors", "False flags grow with viva noise,\nleast for individual vivas")]
for ax, (sc, met, yl, tt) in zip(axs, specs):
    for est, lab, col, mk in pols:
        d = b0[(b0.scenario == sc) & (b0.estimator == est)].sort_values("viva_sd")
        ax.plot(d.viva_sd, d[met], marker=mk, color=col, ms=3.5, lw=1, label=lab)
    for est, lab, ls in [("git", "Repository share only", "--"), ("peer", "Peer (WebPA) only", ":")]:
        ax.axhline(nov[(nov.scenario == sc) & (nov.estimator == est)][met].iloc[0], color="grey", ls=ls, lw=0.9, label=lab)
    ax.set_xlabel("Viva error SD ($\\sigma_v$)"); ax.set_ylabel(yl); ax.set_title(tt, loc="left", fontsize=7)
    ax.set_xticks([0.03, 0.06, 0.10, 0.15, 0.25]); ax.set_xticklabels([".03", ".06", ".10", ".15", ".25"]); ax.margins(x=0.04)
axs[1].set_ylim(0, 1.02); axs[2].set_ylim(0, None)
h, l = axs[0].get_legend_handles_labels()
fig.legend(h, l, fontsize=6, ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.02))
for ax, le in zip(axs, "abc"):
    letter(ax, le)
save(fig, "fig_s3_viva")

# PPV table: sensitivity from the free-rider scenario, false-flag rate from the course-window scenario
rows = []
for est in ["git", "peer", "fused"]:
    r = nov[(nov.scenario == "free_rider") & (nov.estimator == est)].iloc[0]; rw = nov[(nov.scenario == "empirical_windows") & (nov.estimator == est)].iloc[0]
    rows.append(dict(estimator=est, viva_sd=np.nan, sens=r.fr_sens, fpr_fr=r.fr_fpr, fpr_win=rw.fr_fpr))
for sd in [0.06, 0.15]:
    for est in ["team_on_git_flag", "team_on_git_flag_blend", "student_on_flag"]:
        r = b0[(b0.scenario == "free_rider") & (b0.estimator == est) & (b0.viva_sd == sd)].iloc[0]
        rw = b0[(b0.scenario == "empirical_windows") & (b0.estimator == est) & (b0.viva_sd == sd)].iloc[0]
        rows.append(dict(estimator=est, viva_sd=sd, sens=r.fr_sens, fpr_fr=r.fr_fpr, fpr_win=rw.fr_fpr))
PP = pd.DataFrame(rows)
for pi in [0.02, 0.05, 0.10, 0.25]:
    PP[f"ppv_{int(pi*100)}"] = PP.sens * pi / (PP.sens * pi + PP.fpr_win * (1 - pi))
PP.to_csv(P("results", "ppv_table.csv"), index=False)

# ---------------- Study 3: design ----------------
d2 = pd.read_csv(P("results", "design_v2_results.csv"))
hc = pd.read_csv(P("results", "historical_cohort_typeI.csv"))
nul = d2[d2.delta == 0]
fig, (a1, a2, a3) = plt.subplots(1, 3, figsize=(6.8, 2.5), gridspec_kw=dict(wspace=0.5, width_ratios=[1, 1.2, 1]))
vals = [("Student\nOLS", nul.ols.dropna(), "#C44E52"), ("CR2-BM", nul.cr2bm.dropna(), "#1f77b4"), ("Partially\nnested t", nul.pnt.dropna(), "#2ca02c")]
rng = np.random.default_rng(1)
for i, (lab, v, col) in enumerate(vals):
    a1.scatter(i + rng.uniform(-0.15, 0.15, len(v)), v, s=8, color=col, alpha=0.7, lw=0)
    a1.hlines(np.median(v), i - 0.25, i + 0.25, color="black", lw=1.2)
a1.axhline(0.05, color="grey", ls=":", lw=0.8); a1.set_yscale("log")
a1.yaxis.set_minor_formatter(mpl.ticker.NullFormatter())
a1.set_yticks([0.03, 0.05, 0.1, 0.2, 0.3]); a1.set_yticklabels([".03", ".05", ".10", ".20", ".30"])
a1.set_xticks(range(3)); a1.set_xticklabels([v[0] for v in vals], fontsize=6); a1.set_ylabel("Type I error (nominal .05)")
a1.set_title("Cluster-aware tests hold\nnominal size", loc="left", fontsize=7); a1.margins(x=0.08)
pw = d2[d2.delta > 0]
grid_cells = pw[pw.icc_i.isna() & (pw.pn != True) & pw.contam.isna()]
gg = grid_cells[(grid_cells.icc_t == 0.1) & (grid_cells.icc_s == 0.05) & (grid_cells.r2 == 0.3) & (grid_cells.reps == 500)].groupby(["delta", "J"]).cr2bm.mean().reset_index()
cm = plt.cm.Blues(np.linspace(0.45, 1, 4))
for k, dl in enumerate([0.15, 0.2, 0.25, 0.3]):
    d = gg[gg.delta == dl]
    a2.plot(d.J, d.cr2bm, marker="o", ms=3, color=cm[k], lw=1, label=f"delta = {dl:.2f} SD")
a2.axhline(0.8, color="grey", ls=":", lw=0.8); a2.set_xlim(15, 105); a2.set_ylim(0, 1.03)
a2.set_xlabel("Sections randomised (J)"); a2.set_ylabel("Power (CR2-BM)"); a2.legend(fontsize=6, loc="lower right")
a2.set_title("Idealised grid: about 40 sections\ndetect 0.30 SD, about 80 detect 0.20 SD", loc="left", fontsize=7)
for k, it in enumerate(sorted(hc.icc_t.unique())):
    d = hc[hc.icc_t == it]
    a3.plot(d.sigma_cohort, d.typeI, marker="o", ms=3, lw=1, color=["#444444", "#888888"][k % 2], label=f"team ICC {it:g}")
a3.axhline(0.05, color="grey", ls=":", lw=0.8); a3.set_ylim(0, 1); a3.set_xlabel("SD of cohort shock"); a3.set_ylabel("Type I error")
a3.set_title("A two-cohort comparison\ncannot control error", loc="left", fontsize=7); a3.legend(fontsize=6, loc="lower right")
letter(a1, "a"); letter(a2, "b"); letter(a3, "c")
save(fig, "fig_s3_design")
print("figures written to", P("figures"))
