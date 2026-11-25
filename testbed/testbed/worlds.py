"""Executes one team-semester against moto in a given world.

World 'c0'     : no GitOps; every student applies their own changes with a personal IAM
                 user (console/CLI emulation); a shared team-admin user exists.
World 'gitops' : CI applies main on every push (merge / force-push) through
                 AssumeRoleWithWebIdentity on the course apply role.  session_mode
                 'fixed' -> RoleSessionName "GitHubActions" (action default);
                 'actor' -> "gha-<github.actor>-<sha7>" where github.actor is the
                 pusher/merger.  Console hotfixes and scheduled drift checks are
                 interleaved by simulated time.
"""
import heapq, itertools, json
from . import emu
from .history import T0, DAY, HOUR, MARK, hrand, session_name, STAFF

APPLY_RUN_SECONDS = 240


class Clock:
    def __init__(self):
        self.t = 0

    def __call__(self):
        self.t += 2
        return self.t


def _setup(env, sem, ns, clock):
    W = env.world
    W.as_admin()
    clock.t = T0 - 2 * DAY
    iam = W.c["iam"]
    keys, iam_users = {}, {}
    for l in sem.logins + ["team-admin"]:
        un = f"{ns}-{l}"
        iam.create_user(UserName=un)
        k = iam.create_access_key(UserName=un)["AccessKey"]
        keys[l] = {"AccessKeyId": k["AccessKeyId"], "SecretAccessKey": k["SecretAccessKey"]}
        iam_users[un] = l
    trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "sts:AssumeRoleWithWebIdentity",
              "Principal": {"Federated": f"arn:aws:iam::{env.rec.account}:oidc-provider/token.actions.githubusercontent.com"},
              "Condition": {"StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com"}}}]}
    role_arn = iam.create_role(RoleName=f"{ns}-gha-apply", AssumeRolePolicyDocument=json.dumps(trust))["Role"]["Arn"]
    return keys, iam_users, role_arn


def _bootstrap(env, H, ns, clock):
    dep = emu.Deployer(env.world, ns)
    env.world.as_admin()
    clock.t = T0 - DAY
    root = H.nodes[1]
    dep.apply({k: v[0] for k, v in root.snap.items()}, truth_of=lambda k: "bootstrap")
    return dep


def run_c0(env, H, ns):
    sem, rec = H.sem, env.rec
    rec.reset()
    clock = Clock()
    rec.clock = clock
    keys, iam_users, _ = _setup(env, sem, ns, clock)
    dep = _bootstrap(env, H, ns, clock)
    acts = []
    for n in H.nodes.values():
        if n.kind == "pr":
            acts.append((n.adate, 0, "commit", n))
    for hf in sem.hotfixes:
        acts.append((hf["t"], 1, "hotfix", hf))
    acts.sort(key=lambda a: (a[0], a[1]))
    for t, _, kind, obj in acts:
        clock.t = t
        if kind == "commit":
            env.world.as_creds(keys[obj.account])     # credential of the account owner
            desired = dict(dep.state)
            lvs = {}
            for lid in obj.introduced:
                lv = H.lv[lid]
                desired[lv["key"]] = lv["value"]
                lvs[lv["key"]] = lid
            dep.apply(desired, truth_of=lambda k: lvs.get(k))
        else:
            hf = obj
            who = hf["who"] if hf["mode"] == "personal" else "team-admin"
            env.world.as_creds(keys[who])
            rec.truth_tag = hf["lv"]
            dep.set_attr(hf["key"], hf["value"])
            rec.truth_tag = None
    return {"events": list(rec.events), "truth": list(rec.truth), "iam_users": iam_users,
            "ci_role": None, "runs": [], "drift": []}


def schedule_runs(H, sha, fault=None):
    """Apply runs for every push to main.  fault='mergequeue': github.actor is
    github-merge-queue[bot] for merges.  fault='rerun': applies are not serialised (they
    may overlap) and 10% of runs are re-run later (same SHA and github.actor, new attempt
    and triggering_actor), 10 min - 2 days after the original start."""
    p_rerun = {"rerun": 0.10, "rerun_fail": 0.15}.get(fault, 0.0)
    p_fail = 0.05 if fault == "rerun_fail" else 0.0
    runs, prev_end, rid = [], 0, 9_100_000_000 + H.sem.sid * 1000
    for t, mark, pusher, kind in sorted(H.pushes):
        d = 60 + int(hrand(H.sem.seed, "delay", mark) * 180)
        start = t + d if fault == "rerun" else max(t + d, prev_end + 5)
        rid += 1
        actor = "github-merge-queue[bot]" if (fault == "mergequeue" and kind == "merge") else pusher
        runs.append({"run_id": rid, "run_attempt": 1, "event": "push", "job": "apply", "ref": "refs/heads/main",
                     "sha": sha[mark], "mark": mark, "actor": actor, "triggering_actor": actor, "push_kind": kind,
                     "started_at": start, "completed_at": start + APPLY_RUN_SECONDS})
        prev_end = start + APPLY_RUN_SECONDS
        if p_fail and hrand(H.sem.seed, "fail", mark) < p_fail:
            # attempt 1 fails after half of its planned changes; attempt 2 retries 5-30 min later
            runs[-1]["fail_after_frac"] = 0.5
            s2 = start + APPLY_RUN_SECONDS + 300 + int(hrand(H.sem.seed, "retry_t", mark) * 1500)
            runs.append({**runs[-1], "run_attempt": 2, "fail_after_frac": None, "started_at": s2,
                         "completed_at": s2 + APPLY_RUN_SECONDS})
            prev_end = s2 + APPLY_RUN_SECONDS
        if p_rerun and hrand(H.sem.seed, "rerun", mark) < p_rerun:
            s2 = start + 600 + int(hrand(H.sem.seed, "rerun_t", mark) * 2 * DAY)
            trig = H.sem.logins[int(hrand(H.sem.seed, "rerun_who", mark) * 4)]
            runs.append({**runs[-1], "run_attempt": runs[-1]["run_attempt"] + 1, "fail_after_frac": None,
                         "triggering_actor": trig, "started_at": s2, "completed_at": s2 + APPLY_RUN_SECONDS})
    runs.sort(key=lambda r: r["started_at"])
    return runs


def main_at(H, t):
    """mark of main tip at time t (from the push log)."""
    m = 1
    for tp, mark, _, _ in sorted(H.pushes):
        if tp <= t:
            m = mark
    return m


def run_gitops(env, H, sha, R, ns, session_mode, drift, fault=None):
    sem, rec = H.sem, env.rec
    rec.reset()
    clock = Clock()
    rec.clock = clock
    keys, iam_users, role_arn = _setup(env, sem, ns, clock)
    dep = _bootstrap(env, H, ns, clock)
    runs = schedule_runs(H, sha, fault)
    sub = f"repo:course/team-s{sem.sid:03d}:" + ("environment:production" if H.regime == "strict" else "ref:refs/heads/main")
    for r in runs:
        r["session_name"] = "GitHubActions" if session_mode == "fixed" else session_name(r["actor"], r["sha"])
    acts = [(r["started_at"], 0, "run", r) for r in runs]
    for hf in sem.hotfixes:
        t = hf["t"]
        if hf["mode"] == "ci_session":
            prior = [r for r in runs if r["started_at"] <= t]
            if prior:
                last = prior[-1]
                if t - last["started_at"] > 3300:   # OIDC session credentials last 1 h
                    t = last["completed_at"] + 120 + int(hrand(sem.seed, "hfshift", hf["hid"]) * 1500)
                hf["_run"] = last["run_id"]
        acts.append((t, 1, "hotfix", hf))
    if drift:
        for w in (4, 8, 12):
            acts.append((T0 + w * 7 * DAY + 6 * HOUR, 2, "drift", None))
        acts.append((T0 + 13 * 7 * DAY + 2 * DAY, 2, "drift", None))
    acts.sort(key=lambda a: (a[0], a[1]))
    creds_of_run, drift_reports = {}, []
    sts = env.world.c["sts"]
    seq = itertools.count()
    heap = [(a[0], a[1], next(seq), a[2], a[3]) for a in acts]
    heapq.heapify(heap)
    while heap:
        t, _, _, kind, obj = heapq.heappop(heap)
        clock.t = max(clock.t, t) if kind == "step" else t
        if kind == "step":
            r, op, key, val, declared, snap = obj
            env.world.as_creds(creds_of_run[(r["run_id"], r["run_attempt"])])
            if op == "create":
                if key not in dep.ids:
                    rec.truth_tag = snap.get(f"{key}.{MARK}", (None, None))[1]
                    dep.create(key, declared)
                    dep.state[f"{key}.{MARK}"] = declared.get(f"{key}.{MARK}")
            else:
                if key.rsplit(".", 1)[0] in dep.ids:
                    rec.truth_tag = snap[key][1] if key in snap else None
                    dep.set_attr(key, val)
            rec.truth_tag = None
            continue
        if kind == "run" and fault in ("rerun", "rerun_fail"):
            r = obj
            tok = emu.make_jwt({"iss": "https://token.actions.githubusercontent.com", "aud": "sts.amazonaws.com",
                                "sub": sub, "actor": r["actor"], "sha": r["sha"], "run_id": str(r["run_id"]),
                                "ref": "refs/heads/main", "event_name": "push"})
            env.world.as_admin()
            cr = sts.assume_role_with_web_identity(RoleArn=role_arn, RoleSessionName=emu.validate_session_name(r["session_name"]),
                                                   WebIdentityToken=tok, DurationSeconds=3600)["Credentials"]
            creds_of_run[(r["run_id"], r["run_attempt"])] = cr
            creds_of_run[r["run_id"]] = cr
            snap = H.nodes[r["mark"]].snap
            declared = R.snap[r["sha"]]
            steps = [("create", addr, None) for addr in emu.RESOURCES
                     if addr not in dep.ids and any(k.startswith(addr + ".") for k in declared)]
            steps += [("set", k, declared[k]) for k in sorted(declared)
                      if not k.endswith(MARK) and json.dumps(dep.state.get(k)) != json.dumps(declared[k])]
            if r.get("fail_after_frac"):
                steps = steps[:int(len(steps) * r["fail_after_frac"])]
                r["conclusion"] = "failure"
            for i, (op, key, val) in enumerate(steps):      # terraform plan at start, apply over time
                heapq.heappush(heap, (t + 20 + 2 * i, 0.5, next(seq), "step", (r, op, key, val, declared, snap)))
            r["completed_at"] = max(r["completed_at"], t + 20 + 2 * len(steps) + 10)
            continue
        if kind == "run":
            r = obj
            tok = emu.make_jwt({"iss": "https://token.actions.githubusercontent.com", "aud": "sts.amazonaws.com",
                                "sub": sub, "actor": r["actor"], "sha": r["sha"], "run_id": str(r["run_id"]),
                                "ref": "refs/heads/main", "event_name": "push"})
            env.world.as_admin()   # unsigned call in reality; the token is the credential
            cr = sts.assume_role_with_web_identity(RoleArn=role_arn, RoleSessionName=emu.validate_session_name(r["session_name"]),
                                                   WebIdentityToken=tok, DurationSeconds=3600)["Credentials"]
            creds_of_run[r["run_id"]] = cr
            env.world.as_creds(cr)
            snap = H.nodes[r["mark"]].snap
            declared = R.snap[r["sha"]]
            dep.apply(declared, truth_of=lambda k: snap[k][1] if k in snap else None)
        elif kind == "hotfix":
            hf = obj
            if hf["mode"] == "personal":
                env.world.as_creds(keys[hf["who"]])
            elif hf["mode"] == "shared_user":
                env.world.as_creds(keys["team-admin"])
            else:
                env.world.as_creds(creds_of_run[hf["_run"]])
            old = dep.state.get(hf["key"])
            rec.truth_tag = hf["lv"]
            dep.set_attr(hf["key"], hf["value"])
            rec.truth_tag = None
            dep.state[hf["key"]] = old            # console change is not in deployer state
        else:
            m = main_at(H, t)
            s = sha[m]
            tok = emu.make_jwt({"iss": "https://token.actions.githubusercontent.com", "aud": "sts.amazonaws.com",
                                "sub": sub, "actor": STAFF[0], "sha": s, "event_name": "schedule"})
            env.world.as_admin()
            sn = session_name(STAFF[0], s) if session_mode != "fixed" else "GitHubActions"
            cr = sts.assume_role_with_web_identity(RoleArn=role_arn, RoleSessionName=sn, WebIdentityToken=tok)["Credentials"]
            env.world.as_creds(cr)
            findings, live_cache = [], {}
            for k, v in sorted(R.snap[s].items()):
                addr = k.rsplit(".", 1)[0]
                if k.endswith(MARK) or addr not in dep.ids:
                    continue
                if addr not in live_cache:
                    live_cache[addr] = dep.read_resource(addr)
                live = live_cache[addr].get(k.rsplit(".", 1)[1])
                if json.dumps(live) != json.dumps(v):
                    findings.append({"key": k, "declared": v, "live": live})
            drift_reports.append({"at": t, "sha": s, "findings": findings})
    return {"events": list(rec.events), "truth": list(rec.truth), "iam_users": iam_users,
            "ci_role": f"{ns}-gha-apply", "runs": [{k: v for k, v in r.items() if k != "mark"} for r in runs],
            "drift": drift_reports}
