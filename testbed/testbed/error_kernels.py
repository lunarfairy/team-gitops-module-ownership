"""Empirical error kernels for the mark simulation (revision item G).

For each configuration x scenario: per-student-semester errors e = reconstructed share - true
share (raw values, quantiles, histogram), share MAE, free-rider flag rules at reconstructed
share < 0.125 and < 0.10 (sensitivity among true share < 0.10; false-flag rate among true
share >= 0.125), each with 95% cluster-bootstrap CIs over semesters, and the direction of
misattribution: the share of misattributed credit received by people holding each role relative
to the deployed line (merger of the PR, PR opener, git author field, Co-authored-by trailer,
pusher account, module owner; roles can overlap, so shares can sum to > 1), plus credit left
unattributed.  Usage: python -m testbed.error_kernels --root results
"""
import argparse, json, os
import numpy as np
from .aggregate_v2 import load, cells_of, _rng, boot_mean, boot_ratio, B

CONFIGS_RAW = ["C2a", "C2", "C3", "C4"]
CELLS = ["baseline", "freerider", "coauthor", "ghost", "hotfix", "pairpush", "combo_fr_ghostg1_squash", "combo_mix",
         "baseline_mixcal", "baseline_mixcal3", "freerider_mixcal", "freerider_mixcal3"]
BINS = [round(-0.40 + 0.02 * i, 2) for i in range(41)]


def kernel(U, cfg, cell):
    n = len(U)
    idx = _rng(cell + "|" + cfg).integers(0, n, size=(B, n))
    M = [u["configs"][cfg] for u in U]
    T = [[m["true_share"][l] for l in u["logins"]] for m, u in zip(M, U)]
    R = [[m["rec_share"][l] for l in u["logins"]] for m, u in zip(M, U)]
    err = [r - t for a, b in zip(T, R) for t, r in zip(a, b)]
    err_fr = [r - t for a, b in zip(T, R) for t, r in zip(a, b) if t < 0.10]
    out = {"n_semesters": n, "n_student_semesters": len(err),
           "share_error": {"mean": float(np.mean(err)), "sd": float(np.std(err, ddof=1)),
                           "quantiles": {f"q{p:02d}": float(np.percentile(err, p)) for p in (1, 5, 10, 25, 50, 75, 90, 95, 99)},
                           "share_exact_zero": float(np.mean(np.abs(err) < 1e-12)),
                           "histogram": {"bin_edges": BINS, "counts": np.histogram(np.clip(err, -0.399999, 0.399999), bins=BINS)[0].tolist()}},
           "share_error_true_freeriders": {"n": len(err_fr), "mean": float(np.mean(err_fr)) if err_fr else None},
           "share_mae": dict(zip(("est", "ci_low", "ci_high"), boot_mean([m["mae"] for m in M], idx)))}
    for thr, tag in ((0.125, "t0125"), (0.10, "t010")):
        tp = [sum(t < 0.10 and r < thr for t, r in zip(a, b)) for a, b in zip(T, R)]
        pos = [sum(t < 0.10 for t in a) for a in T]
        ff = [sum(t >= 0.125 and r < thr for t, r in zip(a, b)) for a, b in zip(T, R)]
        nn = [sum(t >= 0.125 for t in a) for a in T]
        out[f"freerider_flag_{tag}"] = {
            "sensitivity": dict(zip(("est", "ci_low", "ci_high"), boot_ratio(tp, pos, idx))) if sum(pos) else None,
            "n_true_freeriders": int(sum(pos)),
            "false_flag_rate_true_ge0125": dict(zip(("est", "ci_low", "ci_high"), boot_ratio(ff, nn, idx))),
            "n_true_ge0125": int(sum(nn))}
    if "misattributed_credit" in M[0]:
        tot = sum(m["misattributed_credit"] for m in M)
        ev = sum(m["n"] for m in M)
        roles = {}
        for m in M:
            for r, x in m["misattribution_recipients"].items():
                roles[r] = roles.get(r, 0.0) + x
        out["misattribution_direction"] = {
            "misattributed_credit_per_event": tot / ev if ev else None,
            "unattributed_credit_per_event": sum(m["unattributed_credit"] for m in M) / ev if ev else None,
            "recipient_role_share_of_misattributed_credit": {r: x / tot for r, x in sorted(roles.items())} if tot else {},
            "note": "roles overlap (e.g. opener who also merged); 'other_teammate' = recipient holds none of the roles"}
    if cfg in CONFIGS_RAW:
        out["share_error"]["raw_values"] = [round(x, 5) for x in err]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="results")
    a = ap.parse_args()
    C2 = cells_of(load(os.path.join(a.root, "parts_v2*", "*.jsonl")), "v2")
    res = {"description": __doc__, "cells": {}}
    for cell in CELLS:
        if cell not in C2:
            continue
        U = C2[cell]
        cfgs = [c for c in U[0]["configs"]]
        res["cells"][cell] = {c: kernel(U, c, cell) for c in cfgs}
    json.dump(res, open(os.path.join(a.root, "error_kernels.json"), "w"))
    print({c: {k: (v["share_mae"]["est"], (v["freerider_flag_t0125"]["sensitivity"] or {}).get("est"))
               for k, v in d.items() if k in CONFIGS_RAW} for c, d in res["cells"].items()})


if __name__ == "__main__":
    main()
