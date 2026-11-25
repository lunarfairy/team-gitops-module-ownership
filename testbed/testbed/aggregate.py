"""Aggregate part files -> results CSVs with 95% cluster-bootstrap CIs (semesters are the
resampling unit, B=2000) and a JSON of key numbers.
Usage: python -m testbed.aggregate --parts results/parts --out results
"""
import argparse, glob, json, os
import numpy as np
import pandas as pd
from .attribution import CONFIGS
from .history import SCENARIOS

FR_THRESHOLD = 0.10
B = 2000
# threat mechanisms that do not exist in the no-GitOps world (C0)
NA_C0 = {"squash", "spoof", "rebase", "rubberstamp"}
THREAT_TYPES = ["squash_multi", "spoof", "ghost_g1", "ghost_g2", "ghost_g3", "gift_trailer", "pair",
                "hotfix_personal", "hotfix_shared_user", "hotfix_ci_session", "rewrite"]
NA_C0_TYPES = {"squash_multi", "spoof", "gift_trailer", "rewrite"}


def load(parts):
    rows = []
    for f in sorted(glob.glob(os.path.join(parts, "*.jsonl"))):
        for line in open(f):
            rows.append(json.loads(line))
    return rows


def boot_mean(x, idx):
    x = np.asarray(x, float)
    est = np.nanmean(x)
    bs = np.nanmean(x[idx], axis=1)
    return est, np.nanpercentile(bs, 2.5), np.nanpercentile(bs, 97.5)


def boot_ratio(num, den, idx):
    num, den = np.asarray(num, float), np.asarray(den, float)
    if den.sum() == 0:
        return np.nan, np.nan, np.nan
    est = num.sum() / den.sum()
    n_, d_ = num[idx].sum(1), den[idx].sum(1)
    with np.errstate(invalid="ignore", divide="ignore"):
        bs = n_ / d_
    return est, np.nanpercentile(bs, 2.5), np.nanpercentile(bs, 97.5)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parts", default="results/parts")
    ap.add_argument("--out", default="results")
    a = ap.parse_args()
    rows = load(a.parts)
    errors = [r for r in rows if "error" in r]
    rows = [r for r in rows if "error" not in r]
    rng = np.random.default_rng(20261104)
    out, threat_rows, key = [], [], {}
    for sc in SCENARIOS:
        R = sorted([r for r in rows if r["scenario"] == sc], key=lambda r: r["sid"])
        n = len(R)
        if n == 0:
            continue
        idx = rng.integers(0, n, size=(B, n))
        for cfg in CONFIGS:
            M = [r["configs"][cfg] for r in R]
            na = cfg == "C0" and sc in NA_C0
            def add(metric, est, lo, hi, units):
                out.append({"config": cfg, "scenario": sc, "metric": metric, "estimate": est, "ci_low": lo,
                            "ci_high": hi, "n_semesters": n, "n_units": units, "mechanism_absent_in_world": na})
            add("attribution_accuracy", *boot_mean([m["acc"] for m in M], idx), int(sum(m["n"] for m in M)))
            add("share_mae", *boot_mean([m["mae"] for m in M], idx), 4 * n)
            add("false_flag_rate_clean_events", *boot_ratio([m["false_flag"] * m["n_clean"] if m["n_clean"] else 0 for m in M],
                                                            [m["n_clean"] for m in M], idx), int(sum(m["n_clean"] for m in M)))
            tp = [sum(1 for l in r["logins"] if m["true_share"][l] < FR_THRESHOLD and m["rec_share"][l] < FR_THRESHOLD) for r, m in zip(R, M)]
            pos = [sum(1 for l in r["logins"] if m["true_share"][l] < FR_THRESHOLD) for r, m in zip(R, M)]
            tn = [sum(1 for l in r["logins"] if m["true_share"][l] >= FR_THRESHOLD and m["rec_share"][l] >= FR_THRESHOLD) for r, m in zip(R, M)]
            neg = [sum(1 for l in r["logins"] if m["true_share"][l] >= FR_THRESHOLD) for r, m in zip(R, M)]
            if sum(pos):
                add("freerider_sensitivity", *boot_ratio(tp, pos, idx), int(sum(pos)))
            add("freerider_specificity", *boot_ratio(tn, neg, idx), int(sum(neg)))
            # threat-instance outcomes (scenario-specific instance types); OWN is an
            # accuracy-only reference (it uses no evidence, so flags are not defined)
            if cfg == "OWN":
                continue
            types = sorted({i["type"] for m in M for i in m["instances"]})
            for typ in types:
                cnt = {o: [sum(1 for i in m["instances"] if i["type"] == typ and i["outcome"] == o) for m in M]
                       for o in ("detected", "prevented", "silent", "no_effect")}
                tot = [sum(c[k] for c in cnt.values()) for k in range(n)]
                if sum(tot) == 0:
                    continue
                det = [cnt["detected"][k] + cnt["prevented"][k] for k in range(n)]
                rec = {"config": cfg, "scenario": sc, "threat_type": typ, "n_instances": int(sum(tot)),
                       "mechanism_absent_in_world": cfg == "C0" and typ in NA_C0_TYPES}
                for nm, num in (("detected_or_prevented", det), ("prevented", cnt["prevented"]),
                                ("silent_misattribution", cnt["silent"]), ("no_effect", cnt["no_effect"])):
                    e, lo, hi = boot_ratio(num, tot, idx)
                    rec[nm], rec[nm + "_ci_low"], rec[nm + "_ci_high"] = e, lo, hi
                threat_rows.append(rec)
        # reviewer-credit layer (forge reviews; only C3/C4 receive review evidence)
        rv = [r["review"] for r in R]
        for nm, num, den in (("stamp_detection_sensitivity", [x["tp"] for x in rv], [x["tp"] + x["fn"] for x in rv]),
                             ("stamp_detection_specificity", [x["tn"] for x in rv], [x["tn"] + x["fp"] for x in rv])):
            if sum(den):
                e, lo, hi = boot_ratio(num, den, idx)
                out.append({"config": "C3/C4 review layer", "scenario": sc, "metric": nm, "estimate": e, "ci_low": lo,
                            "ci_high": hi, "n_semesters": n, "n_units": int(sum(den)), "mechanism_absent_in_world": False})
        for nm in ("mae_naive", "mae_heuristic"):
            e, lo, hi = boot_mean([x[nm] for x in rv], idx)
            out.append({"config": "C3/C4 review layer", "scenario": sc, "metric": "reviewer_share_" + nm, "estimate": e,
                        "ci_low": lo, "ci_high": hi, "n_semesters": n, "n_units": 4 * n, "mechanism_absent_in_world": False})
    df = pd.DataFrame(out)
    tdf = pd.DataFrame(threat_rows)
    os.makedirs(a.out, exist_ok=True)
    df.to_csv(os.path.join(a.out, "results_config_scenario_metrics.csv"), index=False, float_format="%.4f")
    tdf.to_csv(os.path.join(a.out, "results_threat_outcomes.csv"), index=False, float_format="%.4f")
    # run summary
    tim = [r["timing"]["total"] for r in rows]
    summ = {"n_jobs": len(rows), "n_errors": len(errors), "n_semesters_per_scenario": {sc: sum(1 for r in rows if r["scenario"] == sc) for sc in SCENARIOS},
            "mean_prs_per_semester": float(np.mean([r["n_prs"] for r in rows])),
            "mean_commit_objects_permissive": float(np.mean([r["n_commits_p"] for r in rows])),
            "mean_write_events": {w: float(np.mean([r["n_events"][w] for r in rows])) for w in ("w0", "w1", "w2", "w3")},
            "total_write_events_recorded": int(sum(sum(r["n_events"].values()) for r in rows)),
            "total_student_events_evaluated_C2": int(sum(r["configs"]["C2"]["n"] for r in rows)),
            "mean_job_seconds": float(np.mean(tim)), "total_job_cpu_seconds": float(np.sum(tim))}
    json.dump(summ, open(os.path.join(a.out, "run_summary.json"), "w"), indent=1)
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
