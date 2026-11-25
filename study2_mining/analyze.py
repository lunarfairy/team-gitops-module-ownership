"""Per-repository measures for Study 2 (ownership, co-change, interfaces, congruence, delivery)."""
import os, re, json, itertools, collections
import numpy as np
from mine_lib import (parse_meta_log, build_identities, is_bot, module_dirs_from_tree, make_file2mod,
                      gini, bus_factor, PR_MERGE, SQUASH)

MAX_MODS_COCHANGE = 10      # commits touching more modules are dropped from pair co-change
STRONG_SUPPORT, STRONG_CONF = 3, 0.5
WINDOW_DAYS = 90
KNOW_SHARE = 0.25           # contributor is 'knowledgeable' of a module at >= this commit share
ENV_PAT = re.compile(r"(^|/)(envs?|environments?|live|stages?|accounts?|regions?|deployments?|stacks?|"
                     r"workspaces?|prod|production|staging|dev|qa|uat|sandbox)(/|$)", re.I)
REG_NAME = re.compile(r"^terraform-[a-z0-9]+-[a-z0-9]", re.I)
SAMPLE_PAT = re.compile(r"\b(course|courses|tutorials?|workshops?|training|trainings|examples?|samples?|demos?|"
                        r"books?|learn|learning|labs?|bootcamp|challenge|udemy|certification|hands on|"
                        r"exercises?|playground|lessons?|class|homework|kata|katas|cookbook)\b", re.I)
SAMPLE_OWNERS = {"aws-samples", "azure-samples", "packtpublishing", "googlecloudplatform-samples",
                 "hashicorp-education", "aws-ia-samples"}

# ------------------------------------------------------------------ HCL light parsing
def _blocks(text, kind):
    """Yield (labels, body) for top-level blocks `kind "l1" ["l2"] {`. Brace matching ignores
    braces inside double-quoted strings and # / // comments (heredocs are rare in these blocks)."""
    for m in re.finditer(r'(?m)^[ \t]*' + kind + r'((?:[ \t]+"[^"\n]*")*)[ \t]*\{', text):
        labels = re.findall(r'"([^"]*)"', m.group(1))
        i = m.end(); depth = 1; n = len(text); in_s = False
        while i < n and depth:
            ch = text[i]
            if in_s:
                if ch == "\\": i += 1
                elif ch == '"': in_s = False
            elif ch == '"': in_s = True
            elif ch == "#" or (ch == "/" and text[i + 1:i + 2] == "/"):
                j = text.find("\n", i); i = n - 1 if j < 0 else j
            elif ch == "{": depth += 1
            elif ch == "}": depth -= 1
            i += 1
        yield labels, text[m.end():i - 1]

def parse_module_dir(path):
    out = dict(n_variables=0, n_outputs=0, n_resources=0, n_data=0, n_remote_state=0,
               n_module_calls=0, local_sources=[], has_backend=False, n_tf_files=0, n_tf_lines=0)
    try: names = os.listdir(path)
    except FileNotFoundError: return out
    for fn in names:
        if not fn.endswith(".tf"): continue
        try: text = open(os.path.join(path, fn), encoding="utf-8", errors="replace").read()
        except OSError: continue
        out["n_tf_files"] += 1; out["n_tf_lines"] += text.count("\n") + 1
        out["n_variables"] += sum(1 for _ in _blocks(text, "variable"))
        out["n_outputs"] += sum(1 for _ in _blocks(text, "output"))
        out["n_resources"] += sum(1 for _ in _blocks(text, "resource"))
        for labels, body in _blocks(text, "data"):
            out["n_data"] += 1
            if labels and labels[0] == "terraform_remote_state": out["n_remote_state"] += 1
        for labels, body in _blocks(text, "module"):
            out["n_module_calls"] += 1
            m = re.search(r'(?m)^\s*source\s*=\s*"([^"]+)"', body)
            if m and (m.group(1).startswith("./") or m.group(1).startswith("../")):
                out["local_sources"].append(m.group(1))
        for labels, body in _blocks(text, "terraform"):
            if re.search(r'(?m)^\s*(backend\s+"|cloud\s*\{)', body): out["has_backend"] = True
    return out

# ------------------------------------------------------------------ git log structures
def parse_files_log(raw):
    d = {}; cur = None
    for line in raw.decode("utf-8", "replace").split("\n"):
        if line.startswith("@@"):
            cur = line[2:].strip(); d[cur] = []
        elif line and cur is not None:
            d[cur].append(line.strip().strip('"'))
    return d

def parse_numstat(raw):
    d = {}; cur = None
    for line in raw.decode("utf-8", "replace").split("\n"):
        if line.startswith("@@"):
            cur = line[2:].strip(); d[cur] = {}
        elif line and cur is not None:
            f = line.split("\t")
            if len(f) >= 3:
                a = int(f[0]) if f[0].isdigit() else 0; b = int(f[1]) if f[1].isdigit() else 0
                d[cur][f[2]] = a + b
    return d

def delivery_units(commits):
    """Walk the first-parent chain from HEAD; each mainline commit 'introduces' the commits reachable
    from its non-first parents that were not introduced earlier. Returns list of units
    (mainline sha, kind, introduced shas incl. itself) in chronological order."""
    by = {c["h"]: c for c in commits}
    if not commits: return []
    head = commits[0]["h"]  # git log order: HEAD first
    main = []; x = head; seenm = set()
    while x in by and x not in seenm:
        seenm.add(x); main.append(x)
        ps = by[x]["parents"]; x = ps[0] if ps else None
    main.reverse()
    seen = set(); units = []
    for m in main:
        intro = [m]; seen.add(m)
        stack = list(by[m]["parents"][1:])
        while stack:
            y = stack.pop()
            if y in seen or y in seenm or y not in by: continue
            seen.add(y); intro.append(y); stack.extend(by[y]["parents"])
        c = by[m]
        if len(c["parents"]) > 1:
            kind = "pr_merge" if PR_MERGE.match(c["s"]) else "other_merge"
        else:
            kind = "squash_pr" if SQUASH.search(c["s"]) else "direct"
        units.append((m, kind, intro))
    return units

# ------------------------------------------------------------------ main per-repo analysis
def analyse_repo(meta_raw, files_raw, head_files, wt_root, info, merge_ids=True, weight="commits",
                 numstat=None, drop_first_frac=0.0, full_outputs=True):
    commits = parse_meta_log(meta_raw)
    pairs = {(c["an"], c["ae"]) for c in commits}
    ids = build_identities(pairs, merge=merge_ids)
    botpair = {p: is_bot(*p) for p in pairs}
    for c in commits:
        c["bot"] = botpair[(c["an"], c["ae"])]; c["id"] = ids[(c["an"], c["ae"])]
    nm = [c for c in commits if len(c["parents"]) <= 1 and not c["bot"]]
    nm.sort(key=lambda c: (c["ct"], c["at"]))
    n_nm_all = len(nm)
    if drop_first_frac > 0:
        nm = nm[int(round(drop_first_frac * len(nm))):]
    keep = {c["h"] for c in nm}
    n_bot = sum(1 for c in commits if c["bot"]); n_merge = sum(1 for c in commits if len(c["parents"]) > 1)
    humans = collections.Counter(c["id"] for c in nm)
    R = dict(full_name=info["full_name"], n_commits_all=len(commits), n_merge_commits=n_merge,
             n_bot_commits=n_bot, n_nonmerge_human=len(nm), n_humans=len(humans),
             n_author_pairs=len(pairs), first_ct=nm[0]["ct"] if nm else None, last_ct=nm[-1]["ct"] if nm else None)
    if not files_raw: return R, [], None
    files = parse_files_log(files_raw)
    mods = module_dirs_from_tree(head_files)
    f2m = make_file2mod(mods)
    R["n_modules"] = len(mods)
    # per-commit module sets (and weights)
    cm = {}; cw = {}
    for c in nm:
        fl = files.get(c["h"], [])
        ms = {}
        for p in fl:
            m = f2m(p)
            if m is None: continue
            w = 1.0
            if weight == "lines":
                w = float((numstat or {}).get(c["h"], {}).get(p, 0))
            ms[m] = ms.get(m, 0.0) + w
        cm[c["h"]] = set(ms); cw[c["h"]] = ms
    touching = [c for c in nm if cm[c["h"]]]
    R["n_commits_touching_modules"] = len(touching)
    R["cross_module_commit_share"] = (float(np.mean([len(cm[c["h"]]) > 1 for c in touching])) if touching else np.nan)
    R["mean_modules_per_commit"] = float(np.mean([len(cm[c["h"]]) for c in touching])) if touching else np.nan
    # ---- per-module ownership
    mod_ids = collections.defaultdict(collections.Counter)
    mod_n = collections.Counter()
    for c in touching:
        for m in cm[c["h"]]:
            w = 1.0 if weight == "commits" else cw[c["h"]][m]
            mod_ids[m][c["id"]] += w; mod_n[m] += 1
    parsed = {}
    if full_outputs:
        for m in mods:
            parsed[m] = parse_module_dir(os.path.join(wt_root, m) if m != "." else wt_root)
    M = []
    for m in sorted(mods):
        cnt = mod_ids.get(m, collections.Counter())
        tot = sum(cnt.values()); vals = list(cnt.values())
        row = dict(full_name=info["full_name"], module=m, n_commits=mod_n.get(m, 0), weight_total=tot,
                   n_contributors=len(cnt),
                   top_share=(max(vals) / tot) if tot > 0 else np.nan,
                   gini=gini(vals) if tot > 0 else np.nan,
                   bus_factor=bus_factor(vals) if tot > 0 else np.nan,
                   owner=(cnt.most_common(1)[0][0] if tot > 0 else None),
                   kind=("root_config" if (ENV_PAT.search(m + "/") or (parsed.get(m, {}).get("has_backend"))) else
                         ("reusable" if m != "." else "root_config")))
        if m in parsed:
            p = parsed[m]
            row.update({k: v for k, v in p.items() if k != "local_sources"})
            tg = []
            for s in p["local_sources"]:
                t = os.path.normpath(os.path.join(m if m != "." else "", s)).replace("\\", "/")
                if t in mods and t != m: tg.append(t)
            row["local_module_edges"] = sorted(set(tg)); row["n_local_module_edges"] = len(set(tg))
            row["interface_size"] = p["n_variables"] + p["n_outputs"]
        M.append(row)
    active = [r for r in M if r["n_commits"] >= 5]
    R["n_modules_active5"] = len(active)
    R["median_module_top_share"] = float(np.median([r["top_share"] for r in active])) if active else np.nan
    R["mean_module_top_share"] = float(np.mean([r["top_share"] for r in active])) if active else np.nan
    R["share_modules_owner_ge50"] = float(np.mean([r["top_share"] >= 0.5 for r in active])) if active else np.nan
    R["share_modules_single_contrib"] = float(np.mean([r["n_contributors"] == 1 for r in active])) if active else np.nan
    R["median_module_gini"] = float(np.nanmedian([r["gini"] for r in active])) if active else np.nan
    R["median_module_bus_factor"] = float(np.median([r["bus_factor"] for r in active])) if active else np.nan
    # distinct owners across active modules
    R["n_distinct_owners"] = len({r["owner"] for r in active})
    # ---- repo-level truck factor (greedy, Avelino-style on modules)
    if active:
        know = {r["module"]: {i for i, v in mod_ids[r["module"]].items() if v / r["weight_total"] >= KNOW_SHARE}
                for r in active}
        alive = {m: set(s) for m, s in know.items()}; removed = 0
        while sum(1 for s in alive.values() if not s) <= len(alive) / 2:
            cand = collections.Counter(i for s in alive.values() for i in s)
            if not cand: break
            top = cand.most_common(1)[0][0]
            for s in alive.values(): s.discard(top)
            removed += 1
        R["truck_factor"] = removed
    # ---- co-change coupling
    pair_sup = collections.Counter(); msup = collections.Counter()
    for c in touching:
        s = cm[c["h"]]
        if len(s) > MAX_MODS_COCHANGE: continue
        for m in s: msup[m] += 1
        for a, b in itertools.combinations(sorted(s), 2): pair_sup[(a, b)] += 1
    act = [r["module"] for r in active]
    npairs = len(act) * (len(act) - 1) // 2
    strong = set()
    for (a, b), s in pair_sup.items():
        if s >= STRONG_SUPPORT and max(s / msup[a], s / msup[b]) >= STRONG_CONF:
            strong.add((a, b))
    acts = set(act)
    strong_act = {p for p in strong if p[0] in acts and p[1] in acts}
    R["n_module_pairs_active"] = npairs
    R["share_pairs_cochanged"] = (sum(1 for (a, b) in pair_sup if a in acts and b in acts) / npairs) if npairs else np.nan
    R["share_pairs_strong"] = (len(strong_act) / npairs) if npairs else np.nan
    confs = [max(s / msup[a], s / msup[b]) for (a, b), s in pair_sup.items() if a in acts and b in acts and s >= STRONG_SUPPORT]
    R["median_conf_supported_pairs"] = float(np.median(confs)) if confs else np.nan
    for r in M:
        m = r["module"]
        r["external_change_ratio"] = (float(np.mean([len(cm[c["h"]]) > 1 for c in touching if m in cm[c["h"]]]))
                                     if r["n_commits"] else np.nan)
        r["n_strong_partners"] = sum(1 for p in strong if m in p)
    # ---- structural vs evolutionary coupling (active modules)
    if full_outputs and npairs:
        edges = set()
        for r in M:
            for t in r.get("local_module_edges", []):
                edges.add(tuple(sorted((r["module"], t))))
        R["n_local_module_edges"] = len(edges)
        R["n_remote_state_refs"] = sum(r.get("n_remote_state", 0) for r in M)
        e_act = {p for p in edges if p[0] in acts and p[1] in acts}
        R["n_edges_active"] = len(e_act)
        if e_act and npairs > len(e_act):
            R["p_strong_given_edge"] = len(e_act & strong_act) / len(e_act)
            R["p_strong_given_noedge"] = (len(strong_act - e_act)) / (npairs - len(e_act))
    # ---- socio-technical congruence (quarterly windows)
    dep = set(strong) | {tuple(sorted((r["module"], t))) for r in M for t in r.get("local_module_edges", [])}
    dep = dep | {tuple(sorted(p)) for p in pair_sup if pair_sup[p] >= 2}
    cr_tot = ca_hit = 0; cr2_tot = ca2_hit = 0
    if touching:
        t0 = touching[0]["ct"]
        win = collections.defaultdict(list)
        for c in touching: win[(c["ct"] - t0) // (WINDOW_DAYS * 86400)].append(c)
        for w, cs in win.items():
            pm = collections.defaultdict(set); pf = collections.defaultdict(set)
            for c in cs:
                pm[c["id"]] |= cm[c["h"]]
                pf[c["id"]] |= {p for p in files.get(c["h"], []) if f2m(p) is not None}
            ppl = sorted(pm)
            for p, q in itertools.combinations(ppl, 2):
                same = bool(pm[p] & pm[q])
                cross = any(tuple(sorted((a, b))) in dep for a in pm[p] for b in pm[q] if a != b)
                actual = bool(pf[p] & pf[q])
                if same or cross:
                    cr_tot += 1; ca_hit += actual
                if cross:
                    cr2_tot += 1; ca2_hit += actual
    R["stc_cr_pairs"] = cr_tot
    R["stc"] = ca_hit / cr_tot if cr_tot else np.nan
    R["stc_crossdep_only"] = ca2_hit / cr2_tot if cr2_tot else np.nan
    # ---- delivery process
    units = delivery_units(commits)
    byh = {c["h"]: c for c in commits}
    via_pr = 0; n_pr_merge = n_squash = n_direct = n_other = 0; pr_cross = []; pr_sizes = []
    for m, kind, intro in units:
        hum = [h for h in intro if h in keep]
        if kind == "pr_merge": n_pr_merge += 1; via_pr += len(hum)
        elif kind == "squash_pr":
            if m in keep: n_squash += 1; via_pr += 1
        elif kind == "direct":
            if m in keep: n_direct += 1
        else: n_other += 1
        if kind in ("pr_merge", "squash_pr"):
            ms = set().union(*[cm.get(h, set()) for h in hum]) if hum else set()
            if ms: pr_cross.append(len(ms) > 1); pr_sizes.append(len(hum))
    n_main_nm = sum(1 for m, k, i in units)
    R["n_pr_merges"] = n_pr_merge; R["n_squash_prs"] = n_squash; R["n_direct_mainline"] = n_direct
    R["n_other_merges"] = n_other
    R["pr_commit_share"] = via_pr / len(nm) if nm else np.nan
    R["squash_share"] = n_squash / (n_squash + n_pr_merge) if (n_squash + n_pr_merge) else np.nan
    R["pr_unit_share"] = (n_squash + n_pr_merge) / (n_squash + n_pr_merge + n_direct + n_other) if units else np.nan
    R["cross_module_pr_share"] = float(np.mean(pr_cross)) if pr_cross else np.nan
    R["n_pr_units_touching_modules"] = len(pr_cross)
    R["mainline_reached_share"] = (sum(len([h for h in i if h in keep]) for _, _, i in units) / len(nm)) if nm else np.nan
    co = [p for p in head_files if p in ("CODEOWNERS", ".github/CODEOWNERS", "docs/CODEOWNERS")]
    R["has_codeowners"] = bool(co)
    R["codeowners_module_rules"] = np.nan
    if co and full_outputs:
        try:
            txt = open(os.path.join(wt_root, co[0]), encoding="utf-8", errors="replace").read()
            rules = [l.split()[0].strip("/") for l in txt.splitlines() if l.strip() and not l.strip().startswith("#")]
            R["codeowners_n_rules"] = len(rules)
            R["codeowners_module_rules"] = sum(1 for r_ in rules if any(r_.rstrip("/*") == m or r_.rstrip("/*").startswith(m + "/") or m.startswith(r_.rstrip("/*") + "/") for m in mods if m != "."))
        except OSError:
            pass
    # ---- top-4 window (repo level, human non-merge commits; lines if weight='lines')
    if weight == "lines":
        tot_id = collections.Counter()
        for c in nm:
            tot_id[c["id"]] += sum((numstat or {}).get(c["h"], {}).values())
    else:
        tot_id = collections.Counter(c["id"] for c in nm)
    top = [v for _, v in tot_id.most_common(4)]
    s4 = sum(top)
    sh = [v / s4 for v in top] + [0.0] * (4 - len(top)) if s4 else [np.nan] * 4
    for k in range(4): R[f"top4_share_{k+1}"] = sh[k]
    R["top1_dominates_top4"] = bool(sh[0] > 0.5) if s4 else np.nan
    allv = sum(tot_id.values())
    R["top1_share_all"] = top[0] / allv if allv else np.nan
    R["top4_share_of_all"] = s4 / allv if allv else np.nan
    return R, M, dict(pair_sup={f"{a}|{b}": s for (a, b), s in pair_sup.items()}, msup=dict(msup))

def classify_stratum(info, M):
    name = info["full_name"].split("/")[1]; owner = info["full_name"].split("/")[0].lower()
    desc = (info.get("description") or "")
    reg = bool(REG_NAME.match(name))
    txt = re.sub(r"[-_.]", " ", name) + " " + desc
    sample = owner in SAMPLE_OWNERS or bool(SAMPLE_PAT.search(txt))
    comp = any(r.get("has_backend") for r in M) or any(r.get("n_local_module_edges", 0) > 0 for r in M) \
        or any(r.get("n_remote_state", 0) > 0 for r in M)
    if reg: st = "collection_registry"
    elif sample: st = "collection_sample"
    elif not comp: st = "collection_uncomposed"
    else: st = "integrated"
    return st, dict(registry_name=reg, sample_keyword=sample, composition_evidence=comp)
