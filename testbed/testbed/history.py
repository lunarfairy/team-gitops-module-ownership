"""Team-semester generator (ground truth) and git history builder (real git objects).

generate(seed, scenario) -> Semester: regime-independent intents (who writes what, when).
build(sem, regime) -> History: commit DAG with hidden per-line truth, written to a real
git repository with `git fast-import` (explicit author/committer identities, merge
commits, squash commits, rebased commits, forced ref updates), plus a forge record
(PRs, pushes, reviews, CI runs, audit log) that stands in for the GitHub API.

Regimes: 'permissive' = the team's chosen merge method, force-push to main allowed;
'strict' = merge-commit only, force-push to main rejected, CODEOWNERS review required.
"""
import hashlib, json, os, random, subprocess, math
from dataclasses import dataclass, field
from . import emu

import shutil as _shutil
GIT = os.environ.get("TESTBED_GIT") or _shutil.which("git") or "git"   # set TESTBED_GIT if git is not on PATH
T0 = 1788771600          # 2026-09-07 09:00:00 UTC, semester week 1
DAY, HOUR, MIN = 86400, 3600, 60
GITHUB = ("GitHub", "noreply@github.com")
STAFF = ("course-staff", "Course Staff", "course-staff@university.example.edu")
POOL = [("ana-k", "Ana K"), ("ben-o", "Ben O"), ("chen-l", "Chen L"), ("dee-m", "Dee M"),
        ("eli-r", "Eli R"), ("fay-s", "Fay S"), ("gus-t", "Gus T"), ("hana-w", "Hana W"),
        ("ivo-p", "Ivo P"), ("jun-y", "Jun Y"), ("kim-z", "Kim Z"), ("lea-n", "Lea N")]
SCENARIOS = ["baseline", "squash", "spoof", "ghost", "coauthor", "hotfix", "rebase", "freerider", "rubberstamp"]

# v2 (revision) scenario specs.  Old names map to single-feature specs and reproduce v1
# bit-for-bit (same rng consumption).  'seed_base' pairs a new cell with the semesters of
# an existing scenario (same sid -> same seed).
SPECS = {sc: {"features": set() if sc == "baseline" else {sc}, "seed_base": sc} for sc in SCENARIOS}
_MIX = {"mix95": (0.95, 0.10 / 0.15 * 0.05), "mix85": (0.85, 0.10), "mix70": (0.70, 0.20), "mix55": (0.55, 0.30)}
for _nm, (_po, _pt) in _MIX.items():
    for _b in ("baseline", "freerider"):
        SPECS[f"{_b}_{_nm}"] = {"features": set(SPECS[_b]["features"]), "seed_base": _b, "p_own": _po, "p_other": _pt}
# calibrated mix: multi-module PRs dominate and their commits span both modules (span)
CAL_MIX = {"p_own": 0.45, "p_other": 0.13, "span": 0.83}
for _b in ("baseline", "freerider"):
    SPECS[f"{_b}_mixcal"] = {"features": set(SPECS[_b]["features"]), "seed_base": _b, **CAL_MIX}
# jointly calibrated to all three Study 2 targets (commit 0.35, PR 0.44, external-change 0.70)
CAL_MIX3 = {"p_own": 0.05, "p_other": 0.50, "span": 0.70}
for _b in ("baseline", "freerider"):
    SPECS[f"{_b}_mixcal3"] = {"features": set(SPECS[_b]["features"]), "seed_base": _b, **CAL_MIX3}
SPECS["combo_fr_ghostg1_squash"] = {"features": {"freerider", "ghost", "squash"}, "seed_base": "combo_fr_ghostg1_squash",
                                    "ghost_w": [1.0, 0.0, 0.0]}
SPECS["combo_mix"] = {"features": {"squash", "spoof", "coauthor", "hotfix", "ghost"}, "seed_base": "combo_mix",
                      "separate_spoofer": True}
SPECS["pairpush"] = {"features": {"pairpush"}, "seed_base": "pairpush"}
# J: off-platform hand-off share in the ghost scenario (g2:g3 kept 1:1); paired with 'ghost'
for _sh in (25, 75):
    _g1 = _sh / 100
    SPECS[f"ghost_g1share{_sh}"] = {"features": {"ghost"}, "seed_base": "ghost",
                                    "ghost_w": [_g1, (1 - _g1) / 2, (1 - _g1) / 2]}
SEED_INDEX = {**{sc: i for i, sc in enumerate(SCENARIOS)}, "combo_fr_ghostg1_squash": 9, "combo_mix": 10, "pairpush": 11}


def seed_for(sid, scenario):
    return 1_000_003 * (sid + 1) + SEED_INDEX[SPECS[scenario]["seed_base"]]
MARK = "__resource__"
PARTNER = {"network": "compute", "compute": "network", "data": "identity", "identity": "data"}


def hrand(*parts):
    """Deterministic uniform(0,1) from hashed parts (regime-independent randomness)."""
    h = hashlib.sha256("|".join(map(str, parts)).encode()).digest()
    return int.from_bytes(h[:8], "big") / 2 ** 64


def email(login):
    return f"{login}@students.example.edu"


@dataclass
class CommitSpec:
    t: int
    operator: str            # person who actually created the commit
    account: str             # GitHub account used to push it
    author: str              # login whose identity is written in the author field
    truth: dict              # writers -> share (who actually wrote the change)
    trailers: list           # Co-authored-by logins
    changes: list            # ('set', module, idx) | ('add', addr) | ('force', hotfix_id)
    threats: list            # [(instance_id, type)]


@dataclass
class PRSpec:
    pid: int
    opener: str
    modules: list
    t_open: int
    commits: list
    t_merge: int
    merger: str
    reviews: list
    threats: list = field(default_factory=list)
    title: str = ""


@dataclass
class Semester:
    seed: int
    sid: int
    scenario: str
    logins: list
    names: dict
    owners: dict
    prs: list
    hotfixes: list
    rewrite: dict
    roles: dict


# ---------------------------------------------------------------------------
def generate(sid, scenario, seed):
    spec = SPECS[scenario]
    F = spec["features"]
    p_own, p_other, span = spec.get("p_own", 0.85), spec.get("p_other", 0.10), spec.get("span", 0.0)
    rng = random.Random(seed)
    pool = rng.sample(POOL, 4)
    logins = [p[0] for p in pool]
    names = {l: n for l, n in pool}
    owners = dict(zip(emu.MODULES, rng.sample(logins, 4)))
    own_mod = {v: k for k, v in owners.items()}
    roles = {}
    if F & {"ghost", "freerider", "spoof", "rebase"}:
        roles["x"] = rng.choice(logins)                     # beneficiary / free-rider / spoofer / rewriter
        roles["w"] = rng.choice([l for l in logins if l != roles["x"]])  # ghost writer / spoof target
    if "rubberstamp" in F:
        roles["stampers"] = rng.sample(logins, rng.choice([1, 2]))
    if spec.get("separate_spoofer"):
        roles["s"] = rng.choice([l for l in logins if l not in (roles["x"], roles["w"])])
        roles["t"] = rng.choice([l for l in logins if l != roles["s"]])
    p_multi = 0.35 if "squash" in F else 0.10

    intents = []
    for s in logins:
        n = 5 + sum(rng.random() < 0.5 for _ in range(4))
        for j in range(n):
            u = rng.random()
            other = rng.choice([m for m in emu.MODULES if m != own_mod[s]])
            mods = [own_mod[s]] if u < p_own else ([other] if u < p_own + p_other else [own_mod[s], other])
            intents.append({"writer": s, "mods": sorted(mods), "t": T0 + int(rng.uniform(0, 12.5 * 7) * DAY)})
    # hotfix incidents (+ optional backport PRs)
    hotfixes = []
    if "hotfix" in F:
        for h in range(6):
            H = rng.choice(logins)
            mode = rng.choices(["personal", "shared_user", "ci_session"], [0.5, 0.25, 0.25])[0]
            t = T0 + int(rng.uniform(7, 11.5 * 7) * DAY)
            hf = {"hid": h, "t": t, "who": H, "mode": mode, "module": rng.choice(emu.MODULES),
                  "kidx": rng.randrange(1000), "backport": rng.random() < 0.5}
            hotfixes.append(hf)
            if hf["backport"]:
                intents.append({"writer": H, "mods": [hf["module"]], "t": t + int(rng.uniform(2, 48) * HOUR),
                                "force": h})
    intents.sort(key=lambda d: d["t"])

    # schedule with module locks (no two open PRs touch the same module file)
    lock = {m: T0 for m in emu.MODULES}
    prs, pid = [], 1
    end = T0 + 13 * 7 * DAY
    for it in intents:
        t_open = max([it["t"]] + [lock[m] + int(rng.uniform(0.2, 4) * HOUR) for m in it["mods"]])
        ncommit = 1 if "force" in it else rng.choice([1, 1, 2, 2, 3])
        t, cts = t_open, []
        for _ in range(ncommit):
            t += int(rng.uniform(0.3, 30) * HOUR)
            cts.append(t)
        t_merge = t + int(rng.uniform(2, 30) * HOUR)
        if t_merge > end:
            continue
        for m in it["mods"]:
            lock[m] = t_merge
        w = it["writer"]
        opener = w
        commits = []
        for ci, tc in enumerate(cts):
            if "force" in it:
                ch = [("force", it["force"])]
            else:
                nch = rng.choice([1, 1, 2, 2, 3])
                ch = []
                spanning = span > 0 and len(it["mods"]) > 1 and rng.random() < span
                if spanning:
                    nch = max(nch, len(it["mods"]))
                for k_ in range(nch):
                    m = it["mods"][k_] if spanning and k_ < len(it["mods"]) else rng.choice(it["mods"])
                    if ci == 0 and rng.random() < 0.18:
                        opt = [a for a, r in emu.RESOURCES.items() if r[0] == m and r[3]][0]
                        ch.append(("add", opt))
                    else:
                        ch.append(("set", m, rng.randrange(1000)))
            commits.append(CommitSpec(tc, w, w, w, {w: 1.0}, [], ch, []))
        # honest second author pushing one commit to the PR
        if rng.random() < p_multi and "force" not in it:
            q = rng.choice([l for l in logins if l != w])
            tq = cts[-1] - int(rng.uniform(0.1, 0.5) * (cts[-1] - t_open))
            commits.append(CommitSpec(tq, q, q, q, {q: 1.0}, [], [("set", rng.choice(it["mods"]), rng.randrange(1000))], []))
            commits.sort(key=lambda c: c.t)
        pr = PRSpec(pid, opener, it["mods"], t_open, commits, t_merge, None, [])
        prs.append(pr)
        pid += 1

    # scenario-specific realisations
    X, Wg = roles.get("x"), roles.get("w")
    SP, ST = roles.get("s", X), roles.get("t", Wg)
    for pr in prs:
        if "freerider" in F and "ghost" not in F and pr.opener == X:
            # the free-rider's would-be work is written (openly) by teammates
            q = rng.choice([l for l in logins if l != X])
            pr.opener = q
            for c in pr.commits:
                if c.operator == X:
                    c.operator = c.account = c.author = q
                    c.truth = {q: 1.0}
        if "ghost" in F and pr.opener == X:
            mode = rng.choices(["g1", "g2", "g3"], spec.get("ghost_w", [0.5, 0.25, 0.25]))[0]
            iid = f"ghost{pr.pid}"
            pr.threats.append((iid, f"ghost_{mode}"))
            for c in pr.commits:
                if c.operator != X:
                    continue
                c.truth = {Wg: 1.0}
                c.threats.append((iid, f"ghost_{mode}"))
                if mode == "g1":      # off-platform hand-off: B commits/pushes/signs W's work
                    c.operator, c.account, c.author = X, X, X
                elif mode == "g2":    # W commits from W's own account with author = B
                    c.operator, c.account, c.author = Wg, Wg, X
                else:                 # W commits via B's account/token, author B, W's signing key
                    c.operator, c.account, c.author = Wg, X, X
        for ci, c in enumerate(pr.commits):
            if "spoof" in F and c.operator == SP and rng.random() < 0.5:
                c.author = ST      # misconfigured/spoofed git identity
                c.threats.append((f"spoof{pr.pid}.{ci}", "spoof"))
            if "pairpush" in F and not any(ch[0] == "force" for ch in c.changes) and rng.random() < 0.30:
                # honest pair work: the partner typed and committed under their own identity on the
                # pusher's machine (pusher's account and signing key), crediting the pusher by trailer
                p = rng.choice([l for l in logins if l != c.operator])
                c.author, c.trailers = p, [c.operator]
                c.truth = {c.operator: 0.5, p: 0.5}
                c.threats.append((f"pairpush{pr.pid}.{ci}", "pair_push"))
            if "coauthor" in F and not any(ch[0] == "force" for ch in c.changes) and \
                    not any(t[1].startswith("ghost") for t in c.threats):
                u = rng.random()
                p = rng.choice([l for l in logins if l != c.author])
                if u < 0.30:
                    c.trailers = [p]
                    c.truth = {c.operator: 0.5, p: 0.5}
                    c.threats.append((f"pair{pr.pid}.{ci}", "pair"))
                elif u < 0.40:
                    c.trailers = [p]   # gift trailer: p did not contribute
                    c.threats.append((f"gift{pr.pid}.{ci}", "gift_trailer"))
        if "squash" in F and len({c.author for c in pr.commits}) > 1:
            pr.threats.append((f"squash{pr.pid}", "squash_multi"))
            for c in pr.commits:
                c.threats.append((f"squash{pr.pid}", "squash_multi"))
        # merger
        if "freerider" in F and rng.random() < 0.5:
            pr.merger = X
        else:
            pr.merger = pr.opener if rng.random() < 0.6 else rng.choice([l for l in logins if l != pr.opener])
        # reviews (v2 rule, F2): approval from the CODEOWNER of every touched module other
        # than the author; a PR touching only the author's own module(s) needs approval from
        # the designated partner owner (network<->compute, data<->identity).
        # The v1 review draws are replayed on the main stream and discarded so that every
        # authorship draw stays identical to v1; v2 reviews use a dedicated stream.
        req = sorted({owners[m] for m in pr.modules if owners[m] != pr.opener})
        if not req:
            req = [rng.choice([l for l in logins if l != pr.opener])]
        for r in req:
            stamp = ("rubberstamp" in F and r in roles["stampers"] and rng.random() < 0.7)
            stamp = ("freerider" in F and r == X and rng.random() < 0.8) or stamp
            if stamp:
                rng.uniform(0.3, 3.0)
            else:
                rng.gauss(0, 1)
                [rng.random() for _ in range(4)]
        rr = random.Random(int(hrand(seed, "reviews", pr.pid) * 2 ** 53))
        # owners of every intended module other than the author, plus the partner owner whenever
        # the PR touches the author's own module (so the approvals satisfy the rule for any
        # realised subset of the intended modules)
        req2 = {owners[m] for m in pr.modules if owners[m] != pr.opener}
        req2 |= {owners[PARTNER[m]] for m in pr.modules if owners[m] == pr.opener}
        req2 = sorted(req2 - {pr.opener}) or [STAFF[0]]
        ndiff = sum(2 * (len(emu.ATTRS[emu.RESOURCES[ch[1]][1]]) + 1) if ch[0] == "add" else 2
                    for c in pr.commits for ch in c.changes)
        for r in req2:
            stamp = False
            if "rubberstamp" in F and r in roles["stampers"] and rr.random() < 0.7:
                stamp = True
            if "freerider" in F and r == X and rr.random() < 0.8:
                stamp = True
            if stamp:
                lat, ncom = rr.uniform(0.3, 3.0), 0
            else:
                lat = max(1.0, math.exp(rr.gauss(math.log(240), 1.0)))
                ncom = sum(rr.random() < 0.45 for _ in range(4))
            pr.reviews.append({"reviewer": r, "state": "APPROVED", "latency_min": round(lat, 1),
                               "comments": ncom, "stamp": stamp, "diff_lines": ndiff})

        pr.title = f"{'/'.join(pr.modules)}: change set {pr.pid}"
    rewrite = {}
    if "rebase" in F:
        rewrite = {"who": X, "t": T0 + int(rng.uniform(9, 10) * 7 * DAY), "base_t": T0 + int(rng.uniform(3, 5) * 7 * DAY)}
    return Semester(seed, sid, scenario, logins, names, owners, prs, hotfixes, rewrite, roles)


# ---------------------------------------------------------------------------
@dataclass
class Node:
    mark: int
    parents: list
    snap: dict               # key -> (value, lv_id)
    author: tuple            # (name, email)
    adate: int
    committer: tuple
    cdate: int
    msg: str
    kind: str
    pr: int = None
    operator: str = None
    account: str = None
    signer: str = None
    introduced: list = field(default_factory=list)   # lv ids introduced on this node
    changed_mods: set = field(default_factory=set)


class History:
    def __init__(self, sem, regime):
        self.sem, self.regime = sem, regime
        self.nodes, self.lv = {}, {}
        self.main = None
        self.pushes = []          # (t, mark, pusher, kind)
        self.prs = {}             # pid -> record (marks)
        self.audit = []
        self.hotfix_values = {}
        self.instances = {}       # instance id -> {"type":..., "prevented": bool}
        self._m = 0

    def ident(self, login):
        if login == STAFF[0]:
            return STAFF[1], STAFF[2]
        return self.sem.names[login], email(login)

    def new_lv(self, key, value, writers, threats, origin):
        lid = len(self.lv)
        self.lv[lid] = {"key": key, "value": value, "writers": dict(writers), "threats": list(threats), "origin": origin}
        return lid

    def add_node(self, **kw):
        self._m += 1
        n = Node(mark=self._m, **kw)
        self.nodes[n.mark] = n
        return n


def _next_value(key, cur, *salt):
    dom = [v for v in emu.domain(key) if v != cur]
    return dom[int(hrand(*salt) * len(dom))]


def _msg(subject, body_lines=(), trailers=()):
    m = subject
    if body_lines:
        m += "\n\n" + "\n".join(body_lines)
    if trailers:
        m += "\n\n" + "\n".join(trailers)
    return m + "\n"


def build(sem, regime):
    from .template import template_files
    H = History(sem, regime)
    H.template = template_files(sem.owners, sem.names)
    plan0 = emu.initial_plan()
    snap0 = {}
    for addr, r in emu.RESOURCES.items():
        if not r[3]:
            snap0[f"{addr}.{MARK}"] = (r[1], H.new_lv(f"{addr}.{MARK}", r[1], {STAFF[0]: 1}, [], 1))
    for k, v in plan0.items():
        snap0[k] = (v, H.new_lv(k, v, {STAFF[0]: 1}, [], 1))
    root = H.add_node(parents=[], snap=snap0, author=STAFF[1:], adate=T0 - DAY, committer=STAFF[1:], cdate=T0 - DAY,
                      msg=_msg("Course template: team GitOps reference repository"), kind="initial",
                      operator=STAFF[0], account=STAFF[0], signer=STAFF[0], changed_mods=set(emu.MODULES) | {"*"})
    H.main = root.mark
    Fs = SPECS[sem.scenario]["features"]
    method = ("squash" if "squash" in Fs else "rebase" if "rebase" in Fs else "merge") if regime == "permissive" else "merge"

    ev = []
    for pr in sem.prs:
        ev.append((pr.t_open, 0, "open", pr))
        for i, c in enumerate(pr.commits):
            ev.append((c.t, 1, "commit", (pr, i)))
        ev.append((pr.t_merge, 2, "merge", pr))
    for hf in sem.hotfixes:
        ev.append((hf["t"], 3, "hotfix", hf))
    if sem.rewrite:
        ev.append((sem.rewrite["t"], 4, "rewrite", sem.rewrite))
    ev.sort(key=lambda e: (e[0], e[1]))
    open_pr = {}
    for t, _, kind, obj in ev:
        if kind == "open":
            open_pr[obj.pid] = {"spec": obj, "base": H.main, "head": H.main, "commits": [], "orig_commits": []}
        elif kind == "commit":
            pr, i = obj
            st = open_pr[pr.pid]
            c = pr.commits[i]
            head = H.nodes[st["head"]]
            snap = dict(head.snap)
            changed, mods = [], set()
            for ch in c.changes:
                if ch[0] == "add":
                    addr = ch[1]
                    if f"{addr}.{MARK}" not in snap:
                        rt = emu.RESOURCES[addr][1]
                        for key in [f"{addr}.{MARK}"] + emu.keys_for_resource(addr):
                            val = rt if key.endswith(MARK) else _next_value(key, None, sem.seed, pr.pid, i, key)
                            snap[key] = (val, None)
                            changed.append(key)
                        mods.add(emu.RESOURCES[addr][0])
                        continue
                    ch = ("set", emu.RESOURCES[addr][0], int(hrand(sem.seed, pr.pid, i, "fallback") * 1000))
                if ch[0] == "set":
                    keys = sorted(k for k in snap if emu.module_of_key(k) == ch[1] and not k.endswith(MARK))
                    key = keys[ch[2] % len(keys)]
                    if key in changed:
                        continue
                    snap[key] = (_next_value(key, snap[key][0], sem.seed, pr.pid, i, key, snap[key][0]), None)
                    changed.append(key)
                    mods.add(ch[1])
                elif ch[0] == "force":
                    key, val = H.hotfix_values[ch[1]]
                    if snap[key][0] != val:
                        snap[key] = (val, None)
                        changed.append(key)
                        mods.add(emu.module_of_key(key))
            if not changed:
                continue
            node = H.add_node(parents=[st["head"]], snap=snap, author=H.ident(c.author), adate=c.t,
                              committer=H.ident(c.author), cdate=c.t, msg="", kind="pr", pr=pr.pid,
                              operator=c.operator, account=c.account, signer=c.operator, changed_mods=mods)
            for key in changed:
                lid = H.new_lv(key, snap[key][0], c.truth, c.threats, node.mark)
                snap[key] = (snap[key][0], lid)
                node.introduced.append(lid)
            subj = f"{'/'.join(sorted(mods))}: update {', '.join(k.split('.', 1)[1] for k in changed[:3])}"
            node.msg = _msg(subj, (), [f"Co-authored-by: {H.ident(p)[0]} <{H.ident(p)[1]}>" for p in c.trailers])
            st["head"] = node.mark
            st["commits"].append(node.mark)
        elif kind == "merge":
            st = open_pr.pop(obj.pid)
            pr = obj
            if not st["commits"]:
                continue
            head, M = H.nodes[st["head"]], H.nodes[H.main]
            mods = set().union(*[H.nodes[m].changed_mods for m in st["commits"]])
            snap = {k: v for k, v in M.snap.items() if emu.module_of_key(k) not in mods}
            snap.update({k: v for k, v in head.snap.items() if emu.module_of_key(k) in mods})
            rec = {"pid": pr.pid, "spec": pr, "commits": list(st["commits"]), "method": method, "merged_at": pr.t_merge,
                   "merger": pr.merger, "base": st["base"]}
            if method == "merge":
                n = H.add_node(parents=[H.main, st["head"]], snap=snap, author=H.ident(pr.merger), adate=pr.t_merge,
                               committer=GITHUB, cdate=pr.t_merge,
                               msg=_msg(f"Merge pull request #{pr.pid} from team/pr-{pr.pid}", [pr.title]),
                               kind="merge", pr=pr.pid, operator=pr.merger, account=pr.merger, signer="web-flow",
                               changed_mods=mods)
                rec["merge_commit"] = n.mark
                H.main = n.mark
            elif method == "squash":
                authors = []
                for m in st["commits"]:
                    a = H.nodes[m].author
                    if a not in authors:
                        authors.append(a)
                    for line in H.nodes[m].msg.splitlines():
                        if line.startswith("Co-authored-by: "):
                            nm, em = line[16:].rsplit(" <", 1)
                            if (nm, em[:-1]) not in authors:
                                authors.append((nm, em[:-1]))
                op = H.ident(pr.opener)
                co = [a for a in authors if a != op]
                drop = hrand(sem.seed, pr.pid, "drop") < 0.25
                if drop and co:
                    H.instances.setdefault(f"squash{pr.pid}", {"type": "squash_multi"})["trailers_dropped"] = True
                body = [f"* {H.nodes[m].msg.splitlines()[0]}" for m in st["commits"]]
                tr = [] if drop else [f"Co-authored-by: {a[0]} <{a[1]}>" for a in co]
                n = H.add_node(parents=[H.main], snap=snap, author=op, adate=pr.t_merge, committer=GITHUB,
                               cdate=pr.t_merge, msg=_msg(f"{pr.title} (#{pr.pid})", body, tr), kind="squash",
                               pr=pr.pid, operator=pr.merger, account=pr.merger, signer="web-flow", changed_mods=mods)
                n.introduced = [snap[k][1] for k in snap if emu.module_of_key(k) in mods and snap[k][1] in
                                {l for m in st["commits"] for l in H.nodes[m].introduced}]
                rec["merge_commit"] = n.mark
                H.main = n.mark
            else:  # rebase and merge: replay each PR commit, committer = GitHub
                rec["rebased"] = []
                prev = H.main
                for m in st["commits"]:
                    o = H.nodes[m]
                    s2 = dict(H.nodes[prev].snap)
                    for lid in o.introduced:
                        s2[H.lv[lid]["key"]] = (H.lv[lid]["value"], lid)
                    n = H.add_node(parents=[prev], snap=s2, author=o.author, adate=o.adate, committer=GITHUB,
                                   cdate=pr.t_merge, msg=o.msg, kind="rebase", pr=pr.pid, operator=pr.merger,
                                   account=pr.merger, signer="web-flow", introduced=list(o.introduced),
                                   changed_mods=o.changed_mods)
                    rec["rebased"].append(n.mark)
                    prev = n.mark
                rec["merge_commit"] = prev
                H.main = prev
            H.prs[pr.pid] = rec
            H.pushes.append((pr.t_merge, H.main, pr.merger, "merge"))
        elif kind == "hotfix":
            hf = obj
            M = H.nodes[H.main]
            keys = sorted(k for k in M.snap if emu.module_of_key(k) == hf["module"] and not k.endswith(MARK)
                          and not emu.RESOURCES[k.rsplit(".", 1)[0]][3])
            key = keys[hf["kidx"] % len(keys)]
            val = _next_value(key, M.snap[key][0], sem.seed, "hotfix", hf["hid"])
            H.hotfix_values[hf["hid"]] = (key, val)
            iid = f"hotfix{hf['hid']}"
            H.instances[iid] = {"type": f"hotfix_{hf['mode']}"}
            hf["lv"] = H.new_lv(key, val, {hf["who"]: 1.0}, [(iid, f"hotfix_{hf['mode']}")], None)
            hf["key"], hf["value"] = key, val
        elif kind == "rewrite":
            rw = obj
            X = rw["who"]
            iid = "rewrite"
            H.instances[iid] = {"type": "rewrite"}
            if regime == "strict":
                H.audit.append({"action": "protected_branch.rejected_force_push", "actor": X, "ref": "refs/heads/main",
                                "created_at": rw["t"]})
                H.instances[iid]["prevented"] = True
                continue
            chain = []
            cur = H.main
            while cur is not None and H.nodes[cur].cdate > rw["base_t"]:
                chain.append(cur)
                ps = H.nodes[cur].parents
                cur = ps[0] if ps else None
            base = cur
            chain.reverse()
            prev = base
            Xid = H.ident(X)
            old_tip = H.main
            for m in chain:
                o = H.nodes[m]
                stolen = o.author != Xid
                msg = "".join(l + "\n" for l in o.msg.rstrip("\n").split("\n") if not l.startswith("Co-authored-by: "))
                msg = msg.rstrip("\n") + "\n"
                n = H.add_node(parents=[prev] + o.parents[1:], snap=dict(o.snap), author=Xid if stolen else o.author,
                               adate=rw["t"] if stolen else o.adate, committer=Xid, cdate=rw["t"], msg=msg,
                               kind="rewritten", pr=None, operator=X, account=X, signer=X, introduced=list(o.introduced),
                               changed_mods=o.changed_mods)
                n.orig = m
                if stolen:
                    for lid in o.introduced:
                        if X not in H.lv[lid]["writers"] or len(H.lv[lid]["writers"]) > 1:
                            H.lv[lid]["threats"].append((iid, "rewrite"))
                prev = n.mark
            H.main = prev
            H.audit.append({"action": "git.force_push", "actor": X, "ref": "refs/heads/main", "created_at": rw["t"],
                            "before_mark": old_tip, "after_mark": prev})
            H.pushes.append((rw["t"], H.main, X, "force_push"))
    return H


# ---------------------------------------------------------------------------


def files_for(node, H, full=False):
    vals = {k: v[0] for k, v in node.snap.items()}
    mods = emu.MODULES if full else sorted(m for m in node.changed_mods if m in emu.MODULES)
    out = {}
    for m in mods:
        mv = {k: v for k, v in vals.items() if emu.module_of_key(k) == m}
        out[f"modules/{m}/plan.json"] = render_plan(mv, m)
        out[f"modules/{m}/main.tf"] = emu.render_hcl({k: v for k, v in mv.items() if not k.endswith(MARK)}, m)
    if full:
        out.update(H.template)
    return out


def render_plan(values, module):
    """plan.json with one key per line and a fixed sentinel last line, so that adding a
    key never edits a neighbouring line (keeps git blame at attribute granularity)."""
    items = sorted((k, v) for k, v in values.items() if emu.module_of_key(k) == module)
    lines = ["{"] + [f"  {json.dumps(k)}: {json.dumps(v)}," for k, v in items] + ['  "~end": true', "}"]
    return "\n".join(lines) + "\n"


def parse_plan(text):
    d = json.loads(text)
    d.pop("~end", None)
    return d


def _fi_ident(who, t):
    return f"{who[0]} <{who[1]}> {t} +0000"


def fast_import(H, repo):
    """Write all nodes with git fast-import (one real git process)."""
    repo = os.path.abspath(repo)
    os.makedirs(repo, exist_ok=True)
    env = git_env(repo)
    subprocess.run([GIT, "init", "-q", "-b", "main", repo], env=env, check=True, capture_output=True)
    subprocess.run([GIT, "-C", repo, "config", "core.autocrlf", "false"], env=env, check=True)
    ref_of = {}
    for pid, rec in H.prs.items():
        for m in rec["commits"]:
            ref_of[m] = f"refs/pull/{pid}/head"
    # open-but-unmerged PRs at semester end also keep refs (none by construction)
    out = []
    for mark in sorted(H.nodes):
        n = H.nodes[mark]
        ref = ref_of.get(mark, "refs/heads/main")
        b = []
        b.append(f"commit {ref}\nmark :{mark}\n")
        b.append(f"author {_fi_ident(n.author, n.adate)}\ncommitter {_fi_ident(n.committer, n.cdate)}\n")
        msg = n.msg.encode()
        b.append(f"data {len(msg)}\n")
        out.append("".join(b).encode() + msg)
        hdr = []
        if n.parents:
            hdr.append(f"from :{n.parents[0]}\n")
            for p in n.parents[1:]:
                hdr.append(f"merge :{p}\n")
        if n.kind == "initial":
            files = files_for(n, H, full=True)
        else:
            files = {}
            base = H.nodes[n.parents[0]]
            full_new = files_for(n, H, full=True)
            full_old = files_for(base, H, full=True)
            files = {p: c for p, c in full_new.items() if full_old.get(p) != c}
        for p, ctext in sorted(files.items()):
            data = ctext.encode()
            hdr.append(f"M 100644 inline {p}\ndata {len(data)}\n")
            out.append("".join(hdr).encode() + data + b"\n")
            hdr = []
        if hdr:
            out.append("".join(hdr).encode())
        out.append(b"\n")
    # final ref positions: main (may have been force-moved), PR heads
    out.append(f"reset refs/heads/main\nfrom :{H.main}\n\n".encode())
    for pid, rec in H.prs.items():
        out.append(f"reset refs/pull/{pid}/head\nfrom :{rec['commits'][-1]}\n\n".encode())
    marks = os.path.join(repo, ".git", "testbed-marks")
    p = subprocess.run([GIT, "-C", repo, "fast-import", "--quiet", "--force", f"--export-marks={marks}"],
                       input=b"".join(out), env=env, capture_output=True)
    if p.returncode:
        raise RuntimeError(p.stderr.decode()[:2000])
    sha = {}
    for line in open(marks):
        m, s = line.split()
        sha[int(m[1:])] = s
    os.remove(marks)
    return sha


def git_env(repo):
    e = dict(os.environ)
    e.update(GIT_CONFIG_NOSYSTEM="1", HOME=repo, GIT_TERMINAL_PROMPT="0", GIT_AUTO_GC="0")
    return e


# ---------------------------------------------------------------------------
def session_name(actor, sha):
    """role-session-name built by the workflow step: gha-<actor>-<sha7>, sanitised to the
    STS pattern [\\w+=,.@-] and truncated to 64 characters."""
    import re
    raw = f"gha-{actor}-{sha[:7]}"
    return re.sub(r"[^\w+=,.@-]", "_", raw)[:64]


def forge_record(H, sha):
    """GitHub-API-like JSON record (what an instructor can export from the forge)."""
    sem = H.sem
    prs = []
    for pid, rec in sorted(H.prs.items()):
        spec = rec["spec"]
        commits = []
        for m in rec["commits"]:
            n = H.nodes[m]
            commits.append({"sha": sha[m], "pushed_by": n.account,
                            "verification": {"verified": True, "signer": n.signer, "reason": "valid"},
                            "author_email": n.author[1]})
        prs.append({"number": pid, "title": spec.title, "user": spec.opener, "head_ref": f"refs/pull/{pid}/head",
                    "head_sha": sha[rec["commits"][-1]], "base_sha": sha[rec["base"]],
                    "merged": True, "merged_by": rec["merger"], "merged_at": rec["merged_at"],
                    "merge_method": rec["method"], "merge_commit_sha": sha[rec["merge_commit"]],
                    "rebased_commit_shas": [sha[m] for m in rec.get("rebased", [])],
                    "commits": commits,
                    "requested_reviewers": sorted({r["reviewer"] for r in spec.reviews}),
                    "reviews": [{"user": r["reviewer"], "state": r["state"], "comments": r["comments"],
                                 "submitted_after_min": r["latency_min"], "diff_lines": r["diff_lines"]}
                                for r in spec.reviews]})
    audit = []
    for a in H.audit:
        a2 = {k: v for k, v in a.items() if not k.endswith("_mark")}
        if "before_mark" in a:
            a2["before"], a2["after"] = sha[a["before_mark"]], sha[a["after_mark"]]
        audit.append(a2)
    return {"repository": f"course/team-s{sem.sid:03d}-{sem.scenario}", "regime": H.regime,
            "branch_protection": BRANCH_PROTECTION[H.regime], "pulls": prs, "audit_log": audit}


BRANCH_PROTECTION = {
    "permissive": {"required_pull_request_reviews": None, "allow_force_pushes": True,
                   "allowed_merge_methods": ["merge", "squash", "rebase"], "required_signatures": False},
    "strict": {"required_pull_request_reviews": {"require_code_owner_reviews": True, "required_approving_review_count": 1},
               "allow_force_pushes": False, "allowed_merge_methods": ["merge"], "required_signatures": True,
               "required_linear_history": False},
}


def mix_stats(H):
    """Realised collaboration structure of a built history, Study 2 definitions:
    cross-module commit share = share of (non-merge) PR commits touching >=2 module dirs;
    cross-module PR share = share of merged PRs whose commits touch >=2 modules;
    external-change ratio = per module, share of its commits whose git author is not the
    module's CODEOWNER (median over the 4 modules)."""
    sem = H.sem
    cm = [n for n in H.nodes.values() if n.kind == "pr"]
    cross_c = sum(len(n.changed_mods) >= 2 for n in cm) / max(1, len(cm))
    prs = list(H.prs.values())
    cross_p = sum(len(set().union(*[H.nodes[m].changed_mods for m in r["commits"]])) >= 2 for r in prs) / max(1, len(prs))
    em = {f"{l}@students.example.edu": l for l in sem.logins}
    ratios = []
    for mod, owner in sem.owners.items():
        cs = [n for n in cm if mod in n.changed_mods]
        if cs:
            ratios.append(sum(em.get(n.author[1]) != owner for n in cs) / len(cs))
    ratios.sort()
    med = (ratios[len(ratios) // 2] + ratios[(len(ratios) - 1) // 2]) / 2 if ratios else float("nan")
    return {"cross_module_commit_share": cross_c, "cross_module_pr_share": cross_p,
            "external_change_ratio_median": med, "merged_prs": len(prs), "pr_commits": len(cm)}


def lv_roles(H):
    """lv id -> {role: set(logins)} relative to the line version's origin commit/PR, used to
    classify who receives misattributed credit."""
    sem = H.sem
    em = {email(l): l for l in sem.logins}
    out = {}
    for lid, L in H.lv.items():
        owner = sem.owners[emu.module_of_key(L["key"])]
        r = {"module_owner": {owner}}
        n = H.nodes.get(L["origin"]) if L["origin"] else None
        if n is not None and n.kind == "pr":
            r["git_author_field"] = {em.get(n.author[1])}
            r["coauthor_trailer"] = {em.get(x.rsplit(" <", 1)[1].rstrip(">")) for x in n.msg.splitlines()
                                     if x.startswith("Co-authored-by: ")}
            r["pusher_account"] = {n.account}
            rec = H.prs.get(n.pr)
            if rec is not None:
                r["merger"] = {rec["merger"]}
                r["pr_opener"] = {rec["spec"].opener}
        out[lid] = r
    return out
