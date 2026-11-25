"""Publication figures from the aggregated CSVs (PDF + PNG, 300 dpi).
Fig 1: attribution accuracy and contribution-share error, configuration x scenario.
Fig 2: threat outcomes (flagged/prevented vs silently misattributed), configuration x threat.
"""
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

CFG_ORDER = ["C0", "C1", "C2a", "C2", "C3p", "C3", "C4"]
CFG_LABEL = {"C0": "C0 personal IAM users", "C1": "C1 shared CI role", "C2a": "C2a session actor only",
             "C2": "C2 actor+SHA session", "C3p": "C3 evidence, permissive repo", "C3": "C3 forge linkage",
             "C4": "C4 + signatures, drift", "OWN": "Module-owner presumption"}
SC_ORDER = ["baseline", "squash", "spoof", "ghost", "coauthor", "hotfix", "rebase", "freerider", "rubberstamp"]
SC_LABEL = {"baseline": "honest baseline", "squash": "squash merges", "spoof": "spoofed author", "ghost": "ghost-writing",
            "coauthor": "co-authored commits", "hotfix": "console hotfix", "rebase": "history rewrite",
            "freerider": "free-rider", "rubberstamp": "rubber-stamping"}
TH_ORDER = ["squash_multi", "spoof", "ghost_g2", "ghost_g3", "ghost_g1", "gift_trailer", "hotfix_personal",
            "hotfix_shared_user", "hotfix_ci_session", "rewrite"]
TH_LABEL = {"squash_multi": "multi-author squash PR", "spoof": "spoofed git author", "ghost_g1": "ghost-writing, off-platform hand-off",
            "ghost_g2": "ghost-writing, writer's own account", "ghost_g3": "ghost-writing, borrowed account",
            "gift_trailer": "unearned Co-authored-by trailer", "hotfix_personal": "console hotfix, personal key",
            "hotfix_shared_user": "console hotfix, shared IAM user", "hotfix_ci_session": "hotfix with reused CI session",
            "rewrite": "force-pushed authorship rewrite"}


def _heat(ax, M, rows, cols, cmap, vmin, vmax, fmt, na_mask=None, fs=6):
    im = ax.imshow(M, cmap=cmap, vmin=vmin, vmax=vmax, aspect="auto")
    for i in range(M.shape[0]):
        for j in range(M.shape[1]):
            v = M[i, j]
            if na_mask is not None and na_mask[i, j]:
                ax.add_patch(Rectangle((j - .5, i - .5), 1, 1, facecolor="white", edgecolor="0.6", hatch="////", lw=0))
                ax.text(j, i, "n/a", ha="center", va="center", fontsize=fs, color="0.35")
                continue
            if np.isnan(v):
                ax.text(j, i, "—", ha="center", va="center", fontsize=fs, color="0.4")
                continue
            rgba = im.cmap(im.norm(v))
            lum = 0.2126 * rgba[0] + 0.7152 * rgba[1] + 0.0722 * rgba[2]
            ax.text(j, i, fmt(v), ha="center", va="center", fontsize=fs, color="black" if lum > 0.5 else "white")
    ax.set_xticks(range(len(cols)))
    ax.set_yticks(range(len(rows)))
    ax.tick_params(length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    return im


def fig_accuracy(df, path, n_sem):
    cfgs = CFG_ORDER + ["OWN"]
    acc = df[df.metric == "attribution_accuracy"].pivot(index="config", columns="scenario", values="estimate").loc[cfgs, SC_ORDER]
    mae = df[df.metric == "share_mae"].pivot(index="config", columns="scenario", values="estimate").loc[cfgs, SC_ORDER]
    na = np.array([[c == "C0" and s in ("squash", "spoof", "rebase", "rubberstamp") for s in SC_ORDER] for c in cfgs])
    fig, axes = plt.subplots(1, 2, figsize=(7.1, 3.6), gridspec_kw={"wspace": 0.12})
    im0 = _heat(axes[0], acc.values, cfgs, SC_ORDER, "viridis", 0.4, 1.0, lambda v: f"{v:.2f}", na)
    im1 = _heat(axes[1], mae.values * 100, cfgs, SC_ORDER, "magma_r", 0, 20, lambda v: f"{v:.1f}", na)
    for ax in axes:
        ax.set_xticklabels([SC_LABEL[s] for s in SC_ORDER], fontsize=6, rotation=40, ha="right", rotation_mode="anchor")
        ax.axhline(len(CFG_ORDER) - 0.5, color="white", lw=2)
    axes[0].set_yticklabels([CFG_LABEL[c] for c in cfgs], fontsize=6)
    axes[1].set_yticklabels([])
    axes[0].set_title("Credit-weighted attribution accuracy (higher = better)", loc="left", fontsize=7)
    axes[1].set_title("Contribution-share error, pp (lower = better)", loc="left", fontsize=7)
    for ax, im, lab, tk in ((axes[0], im0, "share of credit on the true author(s)", [0.4, 0.6, 0.8, 1.0]),
                            (axes[1], im1, "mean |true - reconstructed share|, pp", [0, 5, 10, 15, 20])):
        cb = fig.colorbar(im, ax=ax, orientation="horizontal", fraction=0.05, pad=0.3, aspect=40, ticks=tk)
        cb.set_label(lab, fontsize=6)
        cb.ax.tick_params(labelsize=6)
    for ax, l in zip(axes, "ab"):
        ax.text(-0.07 if l == "b" else -0.62, 1.04, l, transform=ax.transAxes, fontsize=9, fontweight="bold", va="bottom")
    fig.savefig(path + ".pdf", bbox_inches="tight", dpi=300)
    fig.savefig(path + ".png", bbox_inches="tight", dpi=300)
    return fig


def fig_threats(tdf, path):
    t = tdf[tdf.config.isin(CFG_ORDER)]
    det = t.pivot_table(index="threat_type", columns="config", values="detected_or_prevented").reindex(index=TH_ORDER, columns=CFG_ORDER)
    sil = t.pivot_table(index="threat_type", columns="config", values="silent_misattribution").reindex(index=TH_ORDER, columns=CFG_ORDER)
    na = np.array([[c == "C0" and th in ("squash_multi", "spoof", "gift_trailer", "rewrite") for c in CFG_ORDER] for th in TH_ORDER])
    fig, axes = plt.subplots(1, 2, figsize=(7.1, 3.0), gridspec_kw={"wspace": 0.12})
    im0 = _heat(axes[0], det.values * 100, TH_ORDER, CFG_ORDER, "Blues", 0, 100, lambda v: f"{v:.0f}", na)
    im1 = _heat(axes[1], sil.values * 100, TH_ORDER, CFG_ORDER, "Oranges", 0, 100, lambda v: f"{v:.0f}", na)
    for ax in axes:
        ax.set_xticklabels(CFG_ORDER, fontsize=6)
    axes[0].set_yticklabels([TH_LABEL[x] for x in TH_ORDER], fontsize=6)
    axes[1].set_yticklabels([])
    axes[0].set_title("Threat instances flagged or prevented, %", loc="left", fontsize=7)
    axes[1].set_title("Threat instances silently misattributed, %", loc="left", fontsize=7)
    for ax, im in ((axes[0], im0), (axes[1], im1)):
        cb = fig.colorbar(im, ax=ax, orientation="horizontal", fraction=0.05, pad=0.12, aspect=40, ticks=[0, 25, 50, 75, 100])
        cb.set_label("% of threat instances", fontsize=6, labelpad=4)
        cb.ax.tick_params(labelsize=6)
    for ax, l in zip(axes, "ab"):
        ax.text(-0.07 if l == "b" else -0.75, 1.04, l, transform=ax.transAxes, fontsize=9, fontweight="bold", va="bottom")
    fig.savefig(path + ".pdf", bbox_inches="tight", dpi=300)
    fig.savefig(path + ".png", bbox_inches="tight", dpi=300)
    return fig
