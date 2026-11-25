"""Attribution reconstructors.  They see only: the recorded trail (no truth), the git
repository (through gitread), the course roster, and - for C3/C4 - the forge record
(PRs, pushes, reviews, signatures, workflow runs, audit log) and drift reports.

Chain: deployed attribute -> trail event -> CI run (session name) -> commit SHA ->
blame origin -> PR -> author(s) incl. Co-authored-by, with checks that raise flags.

Configs
  OWN : reference - every change credited to the CODEOWNER of the module (no evidence)
  C0  : individual IAM users, no GitOps; credit = event principal
  C1  : GitOps, shared CI role, fixed session "GitHubActions"; CI events linked to the
        main commit current at event time, then git blame (author + trailers)
  C2a : session carries actor+sha; credit = github.actor (the merger/pusher)
  C2  : session carries actor+sha; credit = git blame at the pinned sha
  C3  : C2 + forge linkage (squash/rebase resolved to original PR commits, pusher
        check), run-window and declared-value consistency checks, reachability of the
        pinned sha from main; strict branch protection world
  C4  : C3 + signer==author verification + scheduled drift detection
  C3p : diagnostic - the C3 reconstructor applied to the permissive world (forge
        evidence without the strict branch-protection policy)
  C4sig / C4drift : C4 split - C3 + signer==author only / C3 + drift-to-event joins only
  C2chk    : ablation - C2 + run-window / declared-value / reachability checks, no PR linkage
  C3pnochk : ablation - forge PR linkage (squash/rebase resolution, pusher check) without
             the run-window / declared-value / reachability checks (permissive world)
  v2 (F1): under C2a/C2/C2chk/C3*/C4 a CI session whose name is not gha-<actor>-<sha7>
  fails closed (no credit, flag 'malformed_session'); only C1 uses time linkage.
"""
import bisect, json
from . import emu
from .history import MARK

CONFIGS = ["OWN", "C0", "C1", "C2a", "C2", "C2chk", "C3pnochk", "C3p", "C3", "C4sig", "C4drift", "C4"]


# ---------------------------------------------------------------------------
def decode(events, ci_role):
    """Trail events -> list of change records (key, value) with principal info."""
    reg, lt_data, out = {}, {}, []
    for ev in events:
        if ev["readOnly"] or ev["errorCode"] or ev["eventSource"] == "sts.amazonaws.com":
            continue
        try:
            rec = _decode_one(ev, reg, lt_data, ci_role)
        except (KeyError, IndexError, TypeError):
            rec = None          # e.g. the resource's creation event is missing from the trail
        if rec is not None:
            out.append(rec)
    return out


def _decode_one(ev, reg, lt_data, ci_role):
    if True:
        name, rp, re_ = ev["eventName"], ev["requestParameters"], ev["responseElements"] or {}
        key = val = None
        if name in ("CreateVpc", "CreateSubnet", "CreateSecurityGroup", "CreateLaunchTemplate"):
            tags = {t["Key"]: t["Value"] for ts in rp.get("TagSpecifications", []) for t in ts["Tags"]}
            addr = tags.get("tf_address")
            rid = {"CreateVpc": lambda: re_["Vpc"]["VpcId"], "CreateSubnet": lambda: re_["Subnet"]["SubnetId"],
                   "CreateSecurityGroup": lambda: re_["GroupId"],
                   "CreateLaunchTemplate": lambda: re_["LaunchTemplate"]["LaunchTemplateId"]}[name]()
            if addr is None:
                return None
            reg[rid] = addr
            if name == "CreateLaunchTemplate":
                lt_data[rid] = _lt(rp["LaunchTemplateData"])
            key, val = f"{addr}.{MARK}", emu.RESOURCES[addr][1]
        elif name == "CreateBucket":
            b = rp["Bucket"]
            nm = b.rsplit("-", 2)[-2]
            addr = f"aws_s3_bucket.{nm}"
            reg[b] = addr
            key, val = f"{addr}.{MARK}", "aws_s3_bucket"
        elif name in ("CreateTable", "CreateRole"):
            tags = {t["Key"]: t["Value"] for t in rp.get("Tags", [])}
            if "tf_address" not in tags:
                return None          # course staff role (CI role) - not student infrastructure
            addr = tags["tf_address"]
            reg[rp["TableName"] if name == "CreateTable" else rp["RoleName"]] = addr
            key, val = f"{addr}.{MARK}", emu.RESOURCES[addr][1]
        elif name == "ModifyVpcAttribute":
            key, val = f"{reg[rp['VpcId']]}.enable_dns_hostnames", rp["EnableDnsHostnames"]["Value"]
        elif name == "CreateTags":
            addr, t = reg.get(rp["Resources"][0]), rp["Tags"][0]
            a = {"env": "tag_env", "tier": "tag_tier", "app": "tag_app"}.get(t["Key"])
            if addr is None or a is None:
                return None
            key, val = f"{addr}.{a}", t["Value"]
        elif name == "ModifySubnetAttribute":
            key, val = f"{reg[rp['SubnetId']]}.map_public_ip", rp["MapPublicIpOnLaunch"]["Value"]
        elif name in ("AuthorizeSecurityGroupIngress", "RevokeSecurityGroupIngress"):
            port = rp["IpPermissions"][0]["FromPort"]
            key = f"{reg[rp['GroupId']]}.{'allow_http' if port == 80 else 'allow_ssh'}"
            val = name.startswith("Authorize")
        elif name == "CreateLaunchTemplateVersion":
            rid = rp["LaunchTemplateId"]
            new = _lt(rp["LaunchTemplateData"])
            if rid not in lt_data:
                lt_data[rid] = new
                return None
            diff = [a for a in ("instance_type", "http_tokens", "monitoring") if new[a] != lt_data[rid][a]]
            lt_data[rid] = new
            if not diff:
                return None
            key, val = f"{reg[rid]}.{diff[0]}", new[diff[0]]
        elif name == "PutBucketVersioning":
            key, val = f"{reg[rp['Bucket']]}.versioning", rp["VersioningConfiguration"]["Status"]
        elif name == "PutBucketEncryption":
            key = f"{reg[rp['Bucket']]}.sse"
            val = rp["ServerSideEncryptionConfiguration"]["Rules"][0]["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"]
        elif name == "PutPublicAccessBlock":
            key, val = f"{reg[rp['Bucket']]}.block_public", rp["PublicAccessBlockConfiguration"]["BlockPublicAcls"]
        elif name == "UpdateContinuousBackups":
            key = f"{reg[rp['TableName']]}.pitr"
            val = rp["PointInTimeRecoverySpecification"]["PointInTimeRecoveryEnabled"]
        elif name == "UpdateTable":
            key, val = f"{reg[rp['TableName']]}.deletion_protection", rp["DeletionProtectionEnabled"]
        elif name == "UpdateRole":
            key, val = f"{reg[rp['RoleName']]}.max_session", rp["MaxSessionDuration"]
        elif name == "UpdateRoleDescription":
            key, val = f"{reg[rp['RoleName']]}.description", rp["Description"]
        elif name == "PutRolePolicy":
            doc = json.loads(rp["PolicyDocument"])
            key = f"{reg[rp['RoleName']]}.{rp['PolicyName']}"
            val = "readwrite" if any(x.endswith(":Put*") for x in doc["Statement"][0]["Action"]) else "read"
        else:
            return None
        ui = ev["userIdentity"]
        if ui["type"] == "AssumedRole" and ui["sessionContext"]["sessionIssuer"]["userName"] == ci_role:
            pr = ("ci", ui["arn"].split("/")[-1])
        elif ui["type"] == "IAMUser":
            pr = ("user", ui["userName"])
        else:
            pr = ("other", ui.get("arn"))
        return {"eid": ev["eventID"], "t": ev["eventTime"], "key": key, "value": val, "principal": pr}


def _lt(d):
    return {"instance_type": d.get("InstanceType"), "http_tokens": d.get("MetadataOptions", {}).get("HttpTokens"),
            "monitoring": d.get("Monitoring", {}).get("Enabled")}


# ---------------------------------------------------------------------------
class Ctx:
    def __init__(self, logins, owners, iam_users, R=None, forge=None, runs=None, drift=None):
        self.logins, self.owners, self.iam_users = logins, owners, iam_users
        self.email2login = {f"{l}@students.example.edu": l for l in logins}
        self.R, self.forge, self.runs, self.drift = R, forge, runs or [], drift or []
        if R is not None:
            chain = R.first_parent_chain()
            ch = sorted(((R.c[s]["committer"]["time"], i, s) for i, s in enumerate(reversed(chain))))
            self.chain_t = [c[0] for c in ch]
            self.chain_s = [c[2] for c in ch]
        if forge is not None:
            self.pr_of = {}
            for p in forge["pulls"]:
                for i, c in enumerate(p["commits"]):
                    self.pr_of[c["sha"]] = (p, "commit", i)
                for i, s in enumerate(p["rebased_commit_shas"]):
                    self.pr_of[s] = (p, "rebased", i)
                if p["merge_method"] == "squash":
                    self.pr_of[p["merge_commit_sha"]] = (p, "squash", None)
            self.run_by_session = {}
            for r in self.runs:
                self.run_by_session.setdefault(r["session_name"], []).append(r)

    def authors(self, sha):
        c = self.R.c[sha]
        people = []
        for em in [c["author"]["email"]] + c["coauthors"]:
            l = self.email2login.get(em)
            if l and l not in people:
                people.append(l)
        return {p: 1.0 / len(people) for p in people} if people else {}


def _vals_eq(a, b):
    return json.dumps(a) == json.dumps(b)


def attribute(config, changes, ctx, tol=0):
    res = {}
    for ch in changes:
        kind, who = ch["principal"]
        flags = set()
        if kind == "user":
            login = ctx.iam_users.get(who)
            if login is None:
                continue                         # course staff (bootstrap)
            if config == "OWN":
                res[ch["eid"]] = ({ctx.owners[emu.module_of_key(ch["key"])]: 1.0}, flags)
                continue
            if login == "team-admin":
                res[ch["eid"]] = ({}, {"shared_credential"})
                continue
            if config != "C0":
                flags.add("out_of_band")
            res[ch["eid"]] = ({login: 1.0}, flags)
            continue
        if kind != "ci":
            res[ch["eid"]] = ({}, {"unknown_principal"})
            continue
        if config == "OWN":
            res[ch["eid"]] = ({ctx.owners[emu.module_of_key(ch["key"])]: 1.0}, flags)
            continue
        session = who
        if config == "C1":
            i = bisect.bisect_right(ctx.chain_t, ch["t"]) - 1
            sha = ctx.chain_s[max(i, 0)]
            o = ctx.R.blame(sha, ch["key"])
            res[ch["eid"]] = (ctx.authors(o) if o else {}, flags)
            continue
        if not session.startswith("gha-") or "-" not in session[4:]:
            res[ch["eid"]] = ({}, flags | {"malformed_session"})
            continue
        actor, sha7 = session[4:].rsplit("-", 1)
        if config == "C2a":
            res[ch["eid"]] = ({actor: 1.0} if actor in ctx.logins else {}, flags)
            continue
        sha = ctx.R.resolve(sha7)
        if sha is None:
            flags.add("sha_unresolved")
            i = bisect.bisect_right(ctx.chain_t, ch["t"]) - 1
            sha = ctx.chain_s[max(i, 0)]
        if config == "C2":
            o = ctx.R.blame(sha, ch["key"])
            res[ch["eid"]] = (ctx.authors(o) if o else {}, flags)
            continue
        # ---- C2chk / C3pnochk / C3p / C3 / C4 ---------------------------------
        checks = config in ("C2chk", "C3p", "C3", "C4", "C4sig", "C4drift")
        link = config in ("C3pnochk", "C3p", "C3", "C4", "C4sig", "C4drift")
        sigchk = config in ("C4", "C4sig")
        if checks:
            sruns = ctx.run_by_session.get(session, [])
            if not sruns:
                flags.add("no_run_record")       # evidence missing: cannot check the run window
            elif not [r for r in sruns if r["started_at"] - tol <= ch["t"] <= r["completed_at"] + tol]:
                res[ch["eid"]] = ({}, flags | {"outside_run"})
                continue
            declared = ctx.R.snap.get(sha, {})
            if ch["key"] not in declared or not _vals_eq(declared[ch["key"]], ch["value"]):
                res[ch["eid"]] = ({}, flags | {"unexplained_write"})
                continue
            if sha not in ctx.R.reachable():
                flags.add("sha_not_on_main")
        o = ctx.R.blame(sha, ch["key"])
        if not link:
            res[ch["eid"]] = (ctx.authors(o) if o else {}, flags)
            continue
        info = ctx.pr_of.get(o)
        if info and info[1] == "squash":
            o2 = ctx.R.blame(info[0]["head_sha"], ch["key"])
            info = ctx.pr_of.get(o2) or info
            o = o2 if ctx.pr_of.get(o2) else o
        elif info and info[1] == "rebased":
            o = info[0]["commits"][info[2]]["sha"]
            info = ctx.pr_of.get(o)
        credit = ctx.authors(o)
        if not info or info[1] != "commit":
            flags.add("no_pr_record")
        else:
            crec = info[0]["commits"][info[2]]
            author = ctx.email2login.get(ctx.R.c[o]["author"]["email"])
            pusher = crec.get("pushed_by")
            signer = (crec.get("verification") or {}).get("signer")
            if pusher is None:
                flags.add("no_push_record")
            elif pusher != author:
                flags.add("author_pusher_mismatch")
            if sigchk:
                if signer is None:
                    flags.add("unverified_signature")
                elif signer != author:
                    flags.add("signer_mismatch")
            sig_ok = sigchk and signer is not None and signer != author and signer in ctx.logins
            push_ok = pusher is not None and pusher != author and pusher in ctx.logins
            repl = signer if sig_ok else (pusher if push_ok else None)
            if repl and author in credit:
                share = credit.pop(author)
                credit[repl] = credit.get(repl, 0) + share
        res[ch["eid"]] = (credit, flags)
    if config in ("C4", "C4drift"):
        by_key = {}
        for ch in changes:
            by_key.setdefault(ch["key"], []).append(ch)
        for rep in ctx.drift:
            for f in rep["findings"]:
                cands = [c for c in by_key.get(f["key"], []) if c["t"] <= rep["at"] and _vals_eq(c["value"], f["live"])]
                if cands and cands[-1]["eid"] in res:
                    res[cands[-1]["eid"]][1].add("drift")
    return res


# ---------------------------------------------------------------------------
LEGIT_TAGS = ("pair", "pair_push")     # honest collaboration tags: not threats, counted as clean


def evaluate(changes, att, truth_by_eid, lv, logins, instances_meta, roles_of=None):
    """Per-semester metrics for one config.  truth_by_eid: eid -> lv id (student events)."""
    ev = [c for c in changes if isinstance(truth_by_eid.get(c["eid"]), int)]
    n = len(ev)
    true_sh = {l: 0.0 for l in logins}
    rec_sh = {l: 0.0 for l in logins}
    credits, flagged_clean, n_clean, inst = [], 0, 0, {}
    mis_total, unattributed, mis_roles = 0.0, 0.0, {}
    for c in ev:
        L = lv[truth_by_eid[c["eid"]]]
        w = L["writers"]
        a, flags = att.get(c["eid"], ({}, set()))   # change absent from the observed trail
        cr = sum(min(w.get(p, 0), a.get(p, 0)) for p in set(w) | set(a))
        credits.append(cr)
        unattributed += max(0.0, 1.0 - sum(a.values()))
        roles = roles_of(truth_by_eid[c["eid"]]) if roles_of else {}
        for p, x in a.items():
            ex = x - w.get(p, 0)
            if ex > 1e-9:
                mis_total += ex
                hit = [r for r, mem in roles.items() if p in mem]
                for r in hit or ["other_teammate"]:
                    mis_roles[r] = mis_roles.get(r, 0.0) + ex
        for p in logins:
            true_sh[p] += w.get(p, 0) / n
            rec_sh[p] += a.get(p, 0) / n
        threats = [t for t in L["threats"] if t[1] not in LEGIT_TAGS]
        if not threats:
            n_clean += 1
            flagged_clean += bool(flags)
        for iid, typ in L["threats"]:
            d = inst.setdefault(iid, {"type": typ, "n": 0, "flagged": 0, "mis": 0})
            d["n"] += 1
            d["flagged"] += bool(flags)
            d["mis"] += cr < 0.99
    out_inst = []
    for iid, meta in instances_meta.items():
        if meta.get("prevented"):
            out_inst.append({"iid": iid, "type": meta["type"], "outcome": "prevented"})
    for iid, d in inst.items():
        o = "detected" if d["flagged"] else ("silent" if d["mis"] else "no_effect")
        out_inst.append({"iid": iid, "type": d["type"], "outcome": o, "n_events": d["n"]})
    return {"n": n, "acc": sum(credits) / n if n else None,
            "mae": sum(abs(true_sh[p] - rec_sh[p]) for p in logins) / len(logins),
            "true_share": true_sh, "rec_share": rec_sh, "false_flag": flagged_clean / n_clean if n_clean else None,
            "n_clean": n_clean, "instances": out_inst,
            "misattributed_credit": mis_total, "unattributed_credit": unattributed, "misattribution_recipients": mis_roles}


def review_layer(forge, sem):
    """C3/C4 reviewer-credit layer: rubber-stamp heuristic on forge review records."""
    truth = {}
    for p in sem.prs:
        for r in p.reviews:
            truth[(p.pid, r["reviewer"])] = r["stamp"]
    tp = fp = fn = tn = 0
    genuine_true = {l: 0 for l in sem.logins}
    genuine_rec = {l: 0 for l in sem.logins}
    naive = {l: 0 for l in sem.logins}
    for p in forge["pulls"]:
        for r in p["reviews"]:
            st = truth[(p["number"], r["user"])]
            fl = r["comments"] == 0 and r["submitted_after_min"] < 5
            tp += st and fl
            fp += (not st) and fl
            fn += st and not fl
            tn += (not st) and not fl
            naive[r["user"]] += 1
            genuine_true[r["user"]] += not st
            genuine_rec[r["user"]] += not fl
    def shares(d):
        s = sum(d.values()) or 1
        return {k: v / s for k, v in d.items()}
    gt, gr_, nv = shares(genuine_true), shares(genuine_rec), shares(naive)
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "mae_naive": sum(abs(gt[l] - nv[l]) for l in sem.logins) / 4,
            "mae_heuristic": sum(abs(gt[l] - gr_[l]) for l in sem.logins) / 4}


def review_layer_from_history(H):
    """Review layer computed from the strict-regime history alone (forge reviews do not
    depend on commit SHAs); used to recompute the v2 review layer for v1 semesters."""
    from .history import forge_record
    fake = {m: f"{m:040d}" for m in H.nodes}
    return review_layer(forge_record(H, fake), H.sem)
