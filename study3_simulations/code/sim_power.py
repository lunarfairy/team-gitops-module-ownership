
import sys, json, numpy as np, time
sys.path.insert(0, ".")
from sim_design import gen, cr2_bm
from scipy import stats
shard, nsh = int(sys.argv[1]), int(sys.argv[2]); reps = int(sys.argv[3])
conds = [dict(J=J, icc_s=s, icc_t=0.10, delta=d, h=1.0) for J in (20, 28, 40, 56) for s in (0.05, 0.10) for d in (0.1, 0.2, 0.25, 0.3, 0.35, 0.4, 0.5)]
out = []
for ci, c in enumerate(conds):
    rng = np.random.default_rng([777, ci, shard]); rej = 0; n = 0
    for r in range(reps):
        if r % nsh != shard: continue
        sec, T, team, x, y = gen(rng, **c)
        X = np.column_stack([np.ones_like(y), T, x])
        b, se, df = cr2_bm(X, y, sec)
        rej += 2 * stats.t.sf(abs(b / se), df) < 0.05; n += 1
    out.append(dict(cond=c, rej=int(rej), n=n))
json.dump(out, open(f"out_power/part_{shard}.json", "w"))
