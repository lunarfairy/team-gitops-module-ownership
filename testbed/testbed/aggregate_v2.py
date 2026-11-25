"""v2 aggregation (revision).  Reads v1 parts (results/parts) and v2 parts (results/parts_v2*),
writes, in the v1 CSV schema:
  results_v2_new_rows.csv            new cells + new configs/metrics on v1 cells
  results_config_scenario_metrics_v2_merged.csv   v1 rows + new rows
  results_threat_outcomes_v2.csv     four-way outcomes (prevented / detected / resolved without
                                     flag / silent), per world, all cells (v1 schema + columns)
  v2_checks.json                     v1-vs-v2 per-job equality (F1/F2 confirmation), counts
95% CIs: percentile cluster bootstrap over semesters (B = 2000; rng seeded per cell name).
Fault cells are '<scenario>+<fault>'; '<scenario>+none' is the paired base (same semesters).
"""
import argparse, glob, hashlib, json, os
import numpy as np
import pandas as pd
from .history import SPECS, SCENARIOS

B = 2000
V1_CONFIGS = ["OWN", "C0", "C1", "C2a", "C2", "C3p", "C3", "C4"]
STRICT_CFGS = {"OWN", "C3", "C4", "C4sig", "C4drift", "C3tol", "C4tol"}
WORLD = {"C0": "W0 personal IAM users", "C1": "W1 GitOps fixed session", "C2a": "W2 GitOps actor+SHA (permissive)",
         "C2": "W2 GitOps actor+SHA (permissive)", "C2chk": "W2 GitOps actor+SHA (permissive)",
         "C3pnochk": "W2 GitOps actor+SHA (permissive)", "C3p": "W2 GitOps actor+SHA (permissive)"}
NA_C0 = {"squash", "spoof", "rebase", "rubberstamp"}
NA_C0_TYPES = {"squash_multi", "spoof", "gift_trailer", "rewrite", "pair_push"}


def world_of(cfg):
    return WORLD.get(cfg, "W3 strict protection (identical to W2 unless squash/rebase)")


def load(pattern):
    rows = []
    for f in sorted(glob.glob(pattern)):
        for line in open(f):
            rows.append(json.loads(line))
    return rows


def cells_of(rows, source):
    """Expand job records into (cell, record) units."""
    out = {}
    for r in rows:
        if "error" in r:
            continue
        base = {"sid": r["sid"], "logins": r["logins"], "review": r.get("review"), "mix": r.get("mix_stats"),
                "source": source, "scenario": r["scenario"]}
        out.setdefault(r["scenario"], []).append({**base, "configs": r["configs"]})
        fcs = r.get("fault_configs") or {}
        for fn, cf in fcs.items():
            out.setdefault(f"{r['scenario']}+{fn}", []).append({**base, "configs": cf})
        if fcs:
            out.setdefault(f"{r['scenario']}+none", []).append({**base, "configs": r["configs"]})
    for k in out:
        out[k].sort(key=lambda u: u["sid"])
    return out


def _rng(cell):
    return np.random.default_rng(int(hashlib.sha256(cell.encode()).hexdigest()[:12], 16))


def boot_mean(x, idx):
    x = np.asarray(x, float)
    bs = np.nanmean(x[idx], axis=1)
    return float(np.nanmean(x)), float(np.nanpercentile(bs, 2.5)), float(np.nanpercentile(bs, 97.5))


def boot_ratio(num, den, idx):
    num, den = np.asarray(num, float), np.asarray(den, float)
    if den.sum() == 0:
        return np.nan, np.nan, np.nan
    with np.errstate(invalid="ignore", divide="ignore"):
        bs = num[idx].sum(1) / den[idx].sum(1)
    return float(num.sum() / den.sum()), float(np.nanpercentile(bs, 2.5)), float(np.nanpercentile(bs, 97.5))


def base_scenario(cell):
    return cell.split("+")[0]


def cell_rows(cell, U):
    n = len(U)
    idx = _rng(cell).integers(0, n, size=(B, n))
    feats = SPECS[base_scenario(cell)]["features"]
    rows, trows = [], []
    cfgs = sorted({c for u in U for c in u["configs"]}, key=lambda c: (c not in V1_CONFIGS, c))
    for cfg in cfgs:
        M = [u["configs"].get(cfg) for u in U]
        if any(m is None for m in M):
            continue
        na = cfg == "C0" and bool(feats & NA_C0)

        def add(metric, est, lo, hi, units):
            rows.append({"config": cfg, "scenario": cell, "metric": metric, "estimate": est, "ci_low": lo,
                         "ci_high": hi, "n_semesters": n, "n_units": units, "mechanism_absent_in_world": na})
        add("attribution_accuracy", *boot_mean([m["acc"] for m in M], idx), int(sum(m["n"] for m in M)))
        add("share_mae", *boot_mean([m["mae"] for m in M], idx), 4 * n)
        add("false_flag_rate_clean_events", *boot_ratio([(m["false_flag"] or 0) * m["n_clean"] for m in M],
                                                        [m["n_clean"] for m in M], idx), int(sum(m["n_clean"] for m in M)))
        if "misattributed_credit" in M[0]:
            ev = [m["n"] for m in M]
            add("misattributed_credit_per_event", *boot_ratio([m["misattributed_credit"] for m in M], ev, idx), int(sum(ev)))
            add("unattributed_credit_per_event", *boot_ratio([m["unattributed_credit"] for m in M], ev, idx), int(sum(ev)))
        T = [[m["true_share"][l] for l in u["logins"]] for m, u in zip(M, U)]
        Rr = [[m["rec_share"][l] for l in u["logins"]] for m, u in zip(M, U)]
        for thr, tag in ((0.10, ""), (0.125, "_t0125")):
            tp = [sum(t < 0.10 and r < thr for t, r in zip(a, b)) for a, b in zip(T, Rr)]
            pos = [sum(t < 0.10 for t in a) for a in T]
            if sum(pos):
                add("freerider_sensitivity" + tag, *boot_ratio(tp, pos, idx), int(sum(pos)))
            if tag == "":
                tn = [sum(t >= 0.10 and r >= 0.10 for t, r in zip(a, b)) for a, b in zip(T, Rr)]
                neg = [sum(t >= 0.10 for t in a) for a in T]
                add("freerider_specificity", *boot_ratio(tn, neg, idx), int(sum(neg)))
            ff = [sum(t >= 0.125 and r < thr for t, r in zip(a, b)) for a, b in zip(T, Rr)]
            nn = [sum(t >= 0.125 for t in a) for a in T]
            add("freerider_falseflag_true_ge0125" + (tag or "_t010"), *boot_ratio(ff, nn, idx), int(sum(nn)))
        # threat-instance outcomes (four categories); OWN uses no evidence -> skipped
        if cfg == "OWN":
            continue
        types = sorted({i["type"] for m in M for i in m["instances"]})
        for typ in types:
            def outc(i):
                o = i["outcome"]
                if typ == "squash_multi" and cfg in STRICT_CFGS and "squash" in feats:
                    return "prevented"          # merge-commit-only policy: the squash never happens
                return o
            cnt = {o: [sum(1 for i in m["instances"] if i["type"] == typ and outc(i) == o) for m in M]
                   for o in ("prevented", "detected", "no_effect", "silent")}
            tot = [sum(cnt[o][k] for o in cnt) for k in range(n)]
            if sum(tot) == 0:
                continue
            rec = {"config": cfg, "scenario": cell, "threat_type": typ, "world": world_of(cfg),
                   "n_instances": int(sum(tot)), "mechanism_absent_in_world": cfg == "C0" and typ in NA_C0_TYPES}
            series = {"detected_or_prevented": [cnt["detected"][k] + cnt["prevented"][k] for k in range(n)],
                      "prevented": cnt["prevented"], "detected": cnt["detected"],
                      "resolved_without_flag": cnt["no_effect"], "silent_misattribution": cnt["silent"],
                      "no_effect": cnt["no_effect"]}
            for nm, num in series.items():
                e, lo, hi = boot_ratio(num, tot, idx)
                rec[nm], rec[nm + "_ci_low"], rec[nm + "_ci_high"] = e, lo, hi
            trows.append(rec)
    # review layer (C3/C4 forge evidence)
    rv = [u["review"] for u in U if u["review"]]
    if len(rv) == n:
        for nm, num, den in (("stamp_detection_sensitivity", [x["tp"] for x in rv], [x["tp"] + x["fn"] for x in rv]),
                             ("stamp_detection_specificity", [x["tn"] for x in rv], [x["tn"] + x["fp"] for x in rv])):
            if sum(den):
                e, lo, hi = boot_ratio(num, den, idx)
                rows.append({"config": "C3/C4 review layer", "scenario": cell, "metric": nm, "estimate": e, "ci_low": lo,
                             "ci_high": hi, "n_semesters": n, "n_units": int(sum(den)), "mechanism_absent_in_world": False})
        for nm in ("mae_naive", "mae_heuristic"):
            e, lo, hi = boot_mean([x[nm] for x in rv], idx)
            rows.append({"config": "C3/C4 review layer", "scenario": cell, "metric": "reviewer_share_" + nm, "estimate": e,
                         "ci_low": lo, "ci_high": hi, "n_semesters": n, "n_units": 4 * n, "mechanism_absent_in_world": False})
    # realised collaboration structure of the generator
    mx = [u["mix"] for u in U if u["mix"]]
    if len(mx) == n:
        for k in ("cross_module_commit_share", "cross_module_pr_share", "external_change_ratio_median", "merged_prs", "pr_commits"):
            e, lo, hi = boot_mean([x[k] for x in mx], idx)
            rows.append({"config": "generator", "scenario": cell, "metric": "realised_" + k, "estimate": e, "ci_low": lo,
                         "ci_high": hi, "n_semesters": n, "n_units": n, "mechanism_absent_in_world": False})
    return rows, trows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="results")
    a = ap.parse_args()
    v1 = load(os.path.join(a.root, "parts", "*.jsonl"))
    v2 = load(os.path.join(a.root, "parts_v2*", "*.jsonl"))
    C1, C2 = cells_of(v1, "v1"), cells_of(v2, "v2")
    v1idx = {(r["sid"], r["scenario"]): r for r in v1}
    keys = ["n", "acc", "mae", "true_share", "rec_share", "false_flag", "n_clean", "instances"]
    eq = ne = 0
    diffs = []
    for r in v2:
        o = v1idx.get((r["sid"], r["scenario"]))
        if o is None or "error" in r:
            continue
        for c in V1_CONFIGS:
            same = all(json.dumps(o["configs"][c][k], sort_keys=True) == json.dumps(r["configs"][c][k], sort_keys=True) for k in keys)
            eq += same
            ne += not same
            if not same and len(diffs) < 20:
                diffs.append((r["scenario"], r["sid"], c))
    rev_changed = sum(1 for r in v2 if (r["sid"], r["scenario"]) in v1idx and "error" not in r
                      and json.dumps(r["review"], sort_keys=True) != json.dumps(v1idx[(r["sid"], r["scenario"])]["review"], sort_keys=True))
    use, all_rows, all_t = {}, [], []
    for cell in sorted(set(C1) | set(C2)):
        if cell in C2 and (cell not in C1 or len(C2[cell]) >= len(C1[cell])):
            use[cell] = C2[cell]
            r_, t_ = cell_rows(cell, C2[cell])
        else:
            # v2 covers fewer semesters than v1: v1 rows for the pairs v1 has, v2-subset rows
            # (n_semesters states the subset) for new configurations / metrics
            use[cell] = C1[cell]
            r_, t_ = cell_rows(cell, C1[cell])
            if cell in C2:
                r2, t2 = cell_rows(cell, C2[cell])
                have_r = {(x["config"], x["metric"]) for x in r_}
                have_t = {(x["config"], x["threat_type"]) for x in t_}
                r_ += [x for x in r2 if (x["config"], x["metric"]) not in have_r]
                t_ += [x for x in t2 if (x["config"], x["threat_type"]) not in have_t]
        all_rows += r_
        all_t += t_
    df, tdf = pd.DataFrame(all_rows), pd.DataFrame(all_t)
    v1csv = pd.read_csv(os.path.join(a.root, "results_config_scenario_metrics.csv"))
    have = set(zip(v1csv.config, v1csv.scenario, v1csv.metric))
    new = df[[(c, s, m) not in have for c, s, m in zip(df.config, df.scenario, df.metric)]]
    new.to_csv(os.path.join(a.root, "results_v2_new_rows.csv"), index=False, float_format="%.4f")
    pd.concat([v1csv, new]).to_csv(os.path.join(a.root, "results_config_scenario_metrics_v2_merged.csv"), index=False, float_format="%.4f")
    tdf.to_csv(os.path.join(a.root, "results_threat_outcomes_v2.csv"), index=False, float_format="%.4f")
    df.to_csv(os.path.join(a.root, "results_v2_all_cells_recomputed.csv"), index=False, float_format="%.4f")
    chk = {"v2_jobs": len(v2), "v2_errors": sum("error" in r for r in v2),
           "rerun_config_comparisons_identical": eq, "rerun_config_comparisons_different": ne, "first_differences": diffs,
           "rerun_jobs_with_changed_review_layer": rev_changed,
           "rerun_jobs_compared": sum(1 for r in v2 if (r["sid"], r["scenario"]) in v1idx and "error" not in r),
           "cells": {c: {"n_semesters": len(u), "source": u[0]["source"]} for c, u in sorted(use.items())}}
    json.dump(chk, open(os.path.join(a.root, "v2_checks.json"), "w"), indent=1)
    print(json.dumps({k: v for k, v in chk.items() if k != "cells"}, indent=1))


if __name__ == "__main__":
    main()
