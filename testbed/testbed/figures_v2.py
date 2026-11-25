"""v2 figures: cross-module mix sensitivity (line plot) and fault-injection heatmap."""
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from .figures import _heat

MIX_CELLS = ["baseline_mix95", "baseline", "baseline_mix70", "baseline_mix55", "baseline_mixcal", "baseline_mixcal3"]
FR_CELLS = ["freerider_mix95", "freerider", "freerider_mix70", "freerider_mix55", "freerider_mixcal", "freerider_mixcal3"]
CFG_COL = {"OWN": "#7f7f7f", "C2a": "#d95f02", "C2": "#7570b3", "C3": "#1b9e77", "C4": "#000000"}
CFG_LAB = {"OWN": "module-owner presumption", "C2a": "C2a session actor", "C2": "C2 actor+SHA", "C3": "C3 forge linkage",
           "C4": "C4 + signatures, drift (C2, C3 coincide)"}
FAULTS = ["none", "forge_pr05", "forge_pr20", "forge_push05", "forge_push20", "trail_drop05", "trail_delay15",
          "rerun10_overlap", "rerun15_fail05", "mergequeue"]
FAULT_LAB = {"none": "no fault", "forge_pr05": "PR records -5%", "forge_pr20": "PR records -20%",
             "forge_push05": "push/run records -5%", "forge_push20": "push/run records -20%",
             "trail_drop05": "trail events -5%", "trail_delay15": "trail timestamps +0-15 min",
             "rerun10_overlap": "overlapping applies, 10% re-runs", "rerun15_fail05": "15% re-runs, 5% failed+retried",
             "mergequeue": "merge queue actor"}
F_CFGS = ["C1", "C2a", "C2", "C2chk", "C3p", "C3", "C4", "C3tol", "C4tol"]


def _get(df, cfg, cell, metric):
    r = df[(df.config == cfg) & (df.scenario == cell) & (df.metric == metric)]
    return (float(r.estimate.iloc[0]), float(r.ci_low.iloc[0]), float(r.ci_high.iloc[0])) if len(r) else (np.nan,) * 3


MIX_LAB = ["own 95%", "own 85%\n(v1)", "own 70%", "own 55%", "calib.\ncommit", "calib.\n3 targets"]


def fig_mix(df, path):
    xs = np.arange(len(MIX_CELLS))
    cs = [_get(df, "generator", c, "realised_cross_module_commit_share")[0] for c in MIX_CELLS]
    labs = [f"{l}\n{c:.3f}" for l, c in zip(MIX_LAB, cs)]
    fig, axes = plt.subplots(1, 2, figsize=(7.1, 3.1), gridspec_kw={"wspace": 0.28})
    for cfg, col in CFG_COL.items():
        for ax, metric, scale in ((axes[0], "attribution_accuracy", 1), (axes[1], "share_mae", 100)):
            v = np.array([_get(df, cfg, c, metric) for c in MIX_CELLS]) * scale
            for seg, ls in ((slice(0, 4), "-"), (slice(4, 6), "none")):
                ax.errorbar(xs[seg], v[seg, 0], yerr=[v[seg, 0] - v[seg, 1], v[seg, 2] - v[seg, 0]], color=col, marker="o",
                            ms=3.5, lw=1.2, ls=ls, capsize=2, label=CFG_LAB[cfg] if seg.start == 0 else None)
            if metric == "share_mae" and cfg in ("OWN", "C2a"):
                vf = np.array([_get(df, cfg, c, metric) for c in FR_CELLS]) * scale
                ax.plot(xs[:4], vf[:4, 0], color=col, ls="--", marker="o", mfc="white", ms=3.5, lw=1.0)
                ax.plot(xs[4:], vf[4:, 0], color=col, ls="none", marker="o", mfc="white", ms=3.5)
    for ax in axes:
        ax.axvline(3.5, color="0.7", lw=0.8, ls=":")
        ax.set_xticks(xs)
        ax.set_xticklabels(labs, fontsize=6)
        ax.set_xlabel("PR-intent mix (realised cross-module commit share)")
        ax.margins(0.06)
    axes[0].set_ylabel("attribution accuracy")
    axes[1].set_ylabel("contribution-share error, pp")
    axes[0].set_title("Owner presumption fails as cross-module work grows", loc="left", fontsize=7)
    axes[1].set_title("Share error; dashed/open = free-rider teams", loc="left", fontsize=7)
    axes[0].legend(frameon=False, fontsize=6, loc="lower left", bbox_to_anchor=(0.0, 0.02))
    for ax, l in zip(axes, "ab"):
        ax.text(-0.16, 1.04, l, transform=ax.transAxes, fontsize=9, fontweight="bold")
    fig.savefig(path + ".pdf", bbox_inches="tight", dpi=300)
    fig.savefig(path + ".png", bbox_inches="tight", dpi=300)
    return fig


def fig_faults(df, path):
    fig, axes = plt.subplots(2, 2, figsize=(7.1, 5.6), gridspec_kw={"wspace": 0.09, "hspace": 0.12})
    for j, base in enumerate(("baseline", "combo_mix")):
        for i, (metric, cmap, vmax, fmt) in enumerate((("attribution_accuracy", "viridis", 1.0, lambda v: f"{v:.2f}"),
                                                       ("false_flag_rate_clean_events", "Oranges", 1.0, lambda v: f"{v:.2f}"))):
            M = np.array([[_get(df, c, f"{base}+{f}", metric)[0] for f in FAULTS] for c in F_CFGS])
            ax = axes[i, j]
            _heat(ax, M, F_CFGS, FAULTS, cmap, 0 if i else 0.0, vmax, fmt, fs=5.5)
            ax.set_yticklabels(F_CFGS if j == 0 else [], fontsize=6)
            ax.set_xticklabels([FAULT_LAB[f] for f in FAULTS] if i == 1 else [], fontsize=6, rotation=40, ha="right",
                               rotation_mode="anchor")
            nm = "honest baseline" if base == "baseline" else "realistic threat mix"
            ax.set_title(f"{nm}: {'attribution accuracy' if i == 0 else 'false-flag rate on clean events'}", loc="left", fontsize=7)
            ax.text(-0.12 if j == 0 else -0.04, 1.03, "abcd"[2 * i + j], transform=ax.transAxes, fontsize=9, fontweight="bold",
                    ha="right")
    fig.savefig(path + ".pdf", bbox_inches="tight", dpi=300)
    fig.savefig(path + ".png", bbox_inches="tight", dpi=300)
    return fig
