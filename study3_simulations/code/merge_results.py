"""Merge shard outputs of sim_design.py and sim_power.py into the result tables used in the paper.
python merge_results.py <design_outdir> <power_outdir>"""
import sys, glob, json
import numpy as np, pandas as pd
dd, pd_ = sys.argv[1], sys.argv[2]
agg = {}
for f in glob.glob(dd + "/part_*.json"):
    for c in json.load(open(f)):
        a = agg.setdefault(c["ci"], dict(cond=c["cond"], out={}))
        for k, v in c["out"].items(): a["out"].setdefault(k, []).extend(v)
rows = []
for ci, a in sorted(agg.items()):
    o = {k: np.array(v, float) for k, v in a["out"].items()}
    r = dict(a["cond"]); r["reps"] = len(o["ols_p"])
    for m in ["ols", "cr2bm", "cr2t", "lmmS", "lmmSt", "lmmPN", "lmmPNt"]:
        p = o[m + "_p"]; p = p[~np.isnan(p)]; r[m] = (p < 0.05).mean()
    r["conv_PN"] = np.mean(o["conv"]); r["est_mean"] = o["est"].mean(); r["est_sd"] = o["est"].std()
    rows.append(r)
pd.DataFrame(rows).to_csv("design_results.csv", index=False)
acc = {}
for f in glob.glob(pd_ + "/part_*.json"):
    for r in json.load(open(f)):
        k = (r["cond"]["J"], r["cond"]["icc_s"], r["cond"]["delta"]); a = acc.setdefault(k, [0, 0]); a[0] += r["rej"]; a[1] += r["n"]
PW = pd.DataFrame([dict(J=k[0], icc_s=k[1], delta=k[2], power=v[0] / v[1], reps=v[1]) for k, v in acc.items()]).sort_values(["icc_s", "J", "delta"])
PW.to_csv("power_curves.csv", index=False)
md = []
for (s, J), g in PW.groupby(["icc_s", "J"]):
    g = g.sort_values("delta"); md.append(dict(icc_s=s, J=J, mdes80=np.interp(0.8, g.power.values, g.delta.values) if g.power.max() >= 0.8 else np.nan))
pd.DataFrame(md).to_csv("mdes.csv", index=False)
