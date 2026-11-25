"""Stage-1 history filter: >=50 non-merge human commits and >=3 distinct human identities
(after identity merging and bot exclusion) on the default branch."""
import os, json, collections, pandas as pd
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))  # works with PYTHONSAFEPATH=1
from mine_lib import parse_meta_log, build_identities, is_bot

def summarise(path):
    cs = parse_meta_log(open(path, "rb").read())
    pairs = {(c["an"], c["ae"]) for c in cs}
    ids = build_identities(pairs, merge=True); ids0 = build_identities(pairs, merge=False)
    bot = {p: is_bot(*p) for p in pairs}
    nm = [c for c in cs if len(c["parents"]) <= 1 and not bot[(c["an"], c["ae"])]]
    return dict(n_commits_all=len(cs), n_nonmerge_human=len(nm),
                n_humans=len({ids[(c["an"], c["ae"])] for c in nm}),
                n_humans_nomerge=len({ids0[(c["an"], c["ae"])] for c in nm}),
                n_bot_commits=sum(bot[(c["an"], c["ae"])] for c in cs),
                bot_identities="; ".join(sorted({f"{n} <{e}>" for (n, e), b in bot.items() if b}))[:500])

if __name__ == "__main__":
    st = {}
    for l in open("stage1_status.jsonl"):
        x = json.loads(l); st[x["full_name"]] = x["status"]
    c = pd.read_json("candidates.jsonl", lines=True)
    rows = []
    for r in c.itertuples():
        k = r.full_name.replace("/", "__")
        p = os.path.join("logs1", k + ".log")
        row = dict(full_name=r.full_name, stage1_status=st.get(r.full_name, "not_attempted" if r.size <= 1_000_000 else "excluded_size_gt_1GB"))
        if os.path.exists(p):
            row.update(summarise(p)); row["stage1_status"] = "ok"
        rows.append(row)
    d = pd.DataFrame(rows)
    d["pass_stage1"] = (d.n_nonmerge_human >= 50) & (d.n_humans >= 3)
    d.to_csv("stage1_summary.csv", index=False)
    print(d.stage1_status.value_counts().to_dict(), int(d.pass_stage1.sum()))
