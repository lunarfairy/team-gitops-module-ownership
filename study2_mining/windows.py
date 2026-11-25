"""Course-like 91-day windows (Study 2 revision).
usage: python windows.py <out.csv> <commits.csv.gz> [more commits files ...] [--rule greedy|first]
Input: the per-commit tables written by analyze_ext.py (module-touching non-merge human commits).
Selection rule. For every repository, each UTC calendar day on which a module-touching commit was made is a candidate
window start s; the window is [s, s + 91 days). A window qualifies if its commits come from 3-5 distinct human
identities (active = at least one module-touching commit in the window), touch at least 2 modules, and number at
least 30. Main rule 'greedy': repeatedly take the qualifying window with the most commits (ties: earliest start)
that does not overlap an already selected window, at most 2 per repository. Sensitivity rule 'first': take the
earliest qualifying window, then the earliest qualifying window starting on or after its end (at most 2).
Window measures (commit weighting; a commit counts once for every module it touches):
  top4 normalised shares (commits of the top-4 identities / their sum; zero-padded when only 3 are active);
  window-active modules = modules with >= 3 window commits; owner = top contributor of a module in the window
  (exact ties: all tied identities are co-owners); owner share = median top-contributor share over window-active
  modules; share of window-active modules whose owner holds >= 50% (and > 50%); cross-module commit share;
  distinct_owner = every active identity can be matched to a different window-active module that it owns
  (bipartite matching); outside share = share of commits that touch at least one module the author does not own
  (ownership over all modules touched in the window); fully-outside share = commits touching only modules the
  author does not own."""
import sys, gzip, csv, collections
import numpy as np, pandas as pd

DAY = 86400; WLEN = 91 * DAY
MIN_C, MIN_P, MAX_P, MIN_M, ACT_M = 30, 3, 5, 2, 3

def load(paths):
    fr = [pd.read_csv(p, dtype={"id": str, "modules": str}) for p in paths]
    d = pd.concat(fr, ignore_index=True); d["modules"] = d["modules"].fillna("")
    return d

def candidates(ts, ids, mods):
    starts = np.unique((ts // DAY) * DAY)
    out = []
    for s in starts:
        a = np.searchsorted(ts, s, "left"); b = np.searchsorted(ts, s + WLEN, "left")
        n = b - a
        if n < MIN_C: continue
        p = len(set(ids[a:b]))
        if p < MIN_P or p > MAX_P: continue
        m = len(set().union(*mods[a:b]))
        if m < MIN_M: continue
        out.append((int(s), int(a), int(b), int(n)))
    return out

def select(cands, rule="greedy", k=2):
    chosen = []
    if rule == "greedy":
        for c in sorted(cands, key=lambda c: (-c[3], c[0])):
            if all(abs(c[0] - x[0]) >= WLEN for x in chosen): chosen.append(c)
            if len(chosen) == k: break
    else:
        nxt = -1
        for c in sorted(cands):
            if c[0] >= nxt: chosen.append(c); nxt = c[0] + WLEN
            if len(chosen) == k: break
    return sorted(chosen)

def match_all(people, owns):
    """Bipartite matching: can every person get a distinct module they own?"""
    mt = {}
    def aug(p, seen):
        for m in owns.get(p, ()):
            if m in seen: continue
            seen.add(m)
            if m not in mt or aug(mt[m], seen): mt[m] = p; return True
        return False
    return all(aug(p, set()) for p in people)

def measures(ids, mods):
    n = len(ids); cnt = collections.Counter(ids)
    top = [v for _, v in cnt.most_common(4)]; s4 = sum(top); sh = [v / s4 for v in top] + [0.0] * (4 - len(top))
    mc = collections.defaultdict(collections.Counter)
    for i, ms in zip(ids, mods):
        for m in ms: mc[m][i] += 1
    owners = {}; tops = {}
    for m, c in mc.items():
        mx = max(c.values()); owners[m] = {i for i, v in c.items() if v == mx}; tops[m] = mx / sum(c.values())
    act = [m for m, c in mc.items() if sum(c.values()) >= ACT_M]
    owns_act = collections.defaultdict(set)
    for m in act:
        for i in owners[m]: owns_act[i].add(m)
    owns_all = collections.defaultdict(set)
    for m in mc:
        for i in owners[m]: owns_all[i].add(m)
    people = sorted(cnt)
    out_any = sum(1 for i, ms in zip(ids, mods) if any(m not in owns_all[i] for m in ms))
    out_full = sum(1 for i, ms in zip(ids, mods) if all(m not in owns_all[i] for m in ms))
    r = dict(n_commits=n, n_active=len(people), n_modules_touched=len(mc), n_window_active_modules=len(act),
             top4_1=sh[0], top4_2=sh[1], top4_3=sh[2], top4_4=sh[3], top1_gt50=float(sh[0] > 0.5),
             owner_share_median=float(np.median([tops[m] for m in act])) if act else np.nan,
             n_act_own50=sum(tops[m] >= 0.5 for m in act), n_act_own50s=sum(tops[m] > 0.5 for m in act),
             cross_module_commit_share=float(np.mean([len(ms) > 1 for ms in mods])),
             share_people_owning=float(np.mean([bool(owns_act[p]) for p in people])),
             distinct_owner=float(match_all(people, owns_act)),
             outside_share=out_any / n, fully_outside_share=out_full / n)
    r["share_modules_own50"] = r["n_act_own50"] / len(act) if act else np.nan
    return r

def run(d, rule="greedy"):
    rows = []
    for fn, g in d.groupby("full_name", sort=True):
        g = g.sort_values(["ct", "at", "k"]); ts = g.ct.values.astype(np.int64); ids = g.id.values
        mods = [set(x.split("|")) if x else set() for x in g.modules.values]
        cands = candidates(ts, ids, mods)
        for j, (s, a, b, n) in enumerate(select(cands, rule)):
            r = measures(list(ids[a:b]), mods[a:b]); r.update(full_name=fn, window=j, start_utc=pd.to_datetime(s, unit="s").date().isoformat(),
                                                             n_candidate_starts=len(cands), rule=rule)
            rows.append(r)
    return pd.DataFrame(rows)

if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    rule = "first" if "--rule" in sys.argv and sys.argv[sys.argv.index("--rule") + 1] == "first" else "greedy"
    args = [a for a in args if a not in ("greedy", "first")]
    run(load(args[1:]), rule).to_csv(args[0], index=False); print("DONE")
