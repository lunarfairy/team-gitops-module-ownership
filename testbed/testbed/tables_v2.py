"""Table S-H1 (threat x control dependency), generated from the v2 outcome CSVs.
Usage: python -m testbed.tables_v2 --root results
"""
import argparse, os
import pandas as pd

PRIMARY = {"squash_multi": "squash", "spoof": "spoof", "ghost_g1": "ghost", "ghost_g2": "ghost", "ghost_g3": "ghost",
           "gift_trailer": "coauthor", "hotfix_personal": "hotfix", "hotfix_shared_user": "hotfix",
           "hotfix_ci_session": "hotfix", "rewrite": "rebase", "pair_push": "pairpush", "pair": "coauthor"}
COLS = ["C1", "C2", "C2chk", "C3pnochk", "C3p", "C3", "C4sig", "C4drift", "C4"]
CONTROLS = [("session pinning (actor+SHA)", "C1", "C2"), ("run-window / value / reachability checks", "C2", "C2chk"),
            ("forge PR linkage (squash/rebase resolution, pusher check)", "C2", "C3pnochk"),
            ("checks on top of forge linkage", "C3pnochk", "C3p"),
            ("merge-commit-only + no-force-push + CODEOWNERS policy", "C3p", "C3"),
            ("signature verification (signer == author)", "C3", "C4sig"), ("scheduled drift detection", "C3", "C4drift")]


def code(r):
    parts = []
    for k, lab in (("prevented", "P"), ("detected", "D"), ("resolved_without_flag", "R"), ("silent_misattribution", "S")):
        if r[k] >= 0.005:
            parts.append(f"{lab}{100 * r[k]:.0f}")
    return " ".join(parts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="results")
    a = ap.parse_args()
    t = pd.read_csv(os.path.join(a.root, "results_threat_outcomes_v2.csv"))
    m = pd.read_csv(os.path.join(a.root, "results_v2_all_cells_recomputed.csv"))
    lines = ["# Table S-H1. Threat x control dependency (v2 data)", "",
             "Cell entries: share of threat instances that were P = prevented by policy, D = detected (flagged), "
             "R = correctly resolved without a flag, S = silently misattributed (percent; categories < 0.5% omitted). "
             "'Neutralised by' = the first single control whose addition lowers the silent share by >= 50 percentage points.", "",
             "| threat (cell, n per config) | " + " | ".join(COLS) + " | neutralised by |", "|---" * (len(COLS) + 2) + "|"]
    for typ, cell in PRIMARY.items():
        sub = t[(t.threat_type == typ) & (t.scenario == cell)].set_index("config")
        if sub.empty:
            continue
        cells = [code(sub.loc[c]) if c in sub.index else "-" for c in COLS]
        neut = []
        for lab, a_, b_ in CONTROLS:
            if a_ in sub.index and b_ in sub.index and sub.loc[a_, "silent_misattribution"] - sub.loc[b_, "silent_misattribution"] >= 0.5:
                neut.append(lab)
        if not neut and "C1" in sub.index and sub.loc["C1", "silent_misattribution"] < 0.005 and sub.loc["C1", "detected"] > 0.5:
            neut = ["principal check on non-CI writes (already at C1)"]
        if typ.startswith("pair"):
            neut = ["(legitimate collaboration; S/D here are costs)"]
        n = ",".join(sorted({str(int(x)) for x in sub.n_instances}))
        lines.append(f"| {typ} ({cell}, n={n}) | " + " | ".join(cells) + " | " + ("; ".join(neut) or "none") + " |")
    lines += ["", "## C3p (forge evidence, permissive repository) vs C3 (same reconstructor, strict branch protection)", "",
              "| scenario | accuracy C3p | accuracy C3 | false-flag rate C3p | false-flag rate C3 |", "|---|---|---|---|---|"]
    for sc in ["baseline", "squash", "spoof", "ghost", "coauthor", "hotfix", "rebase", "freerider", "rubberstamp", "pairpush",
               "combo_fr_ghostg1_squash", "combo_mix"]:
        def g(cfg, met):
            r = m[(m.config == cfg) & (m.scenario == sc) & (m.metric == met)]
            return f"{r.estimate.iloc[0]:.3f} [{r.ci_low.iloc[0]:.3f}, {r.ci_high.iloc[0]:.3f}]" if len(r) else "-"
        lines.append(f"| {sc} | {g('C3p', 'attribution_accuracy')} | {g('C3', 'attribution_accuracy')} | "
                     f"{g('C3p', 'false_flag_rate_clean_events')} | {g('C3', 'false_flag_rate_clean_events')} |")
    open(os.path.join(a.root, "table_S_H1_threat_control.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
