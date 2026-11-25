"""Run (semester, scenario) jobs.  Usage (one process per part):
    python -m testbed.run --part 3 --nparts 16 --semesters 200 --out results/parts
Each job: generate -> build permissive (+ strict when the policy changes history) ->
fast-import -> deploy C0 world, GitOps fixed-session world, GitOps actor+sha world
(+ strict world) in moto -> reconstruct all configs -> metrics (JSON line).
"""
import argparse, json, os, shutil, sys, tempfile, time, traceback
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
import boto3
from moto import mock_aws
from . import emu, history as hist, gitread, worlds, attribution as att

STRICT_FEATURES = {"squash", "rebase"}   # features whose history changes under strict protection
OBS_FAULTS = ["forge_pr05", "forge_pr20", "forge_push05", "forge_push20", "trail_drop05", "trail_delay15"]
DEPLOY_FAULTS = ["rerun10_overlap", "rerun15_fail05", "mergequeue"]


class Env:
    def __init__(self):
        self.mock = mock_aws()
        self.mock.start()
        self.rec = emu.TrailRecorder()
        self.world = emu.AwsWorld(self.rec, boto3.session.Session())
        self.k = 0


def _obs_fault(name, seed, Wd, forge):
    """Observation-model faults applied to what the reconstructor receives."""
    events, f2 = Wd["events"], forge
    if name.startswith("forge_pr"):
        p = int(name[-2:]) / 100
        f2 = {**forge, "pulls": [pr for pr in forge["pulls"] if hist.hrand(seed, name, "pr", pr["number"]) >= p]}
    elif name.startswith("forge_push"):
        p = int(name[-2:]) / 100
        pulls = []
        for pr in forge["pulls"]:
            cs = []
            for c in pr["commits"]:
                if hist.hrand(seed, name, "push", c["sha"]) < p:
                    c = {**c, "pushed_by": None, "verification": None}
                cs.append(c)
            pulls.append({**pr, "commits": cs})
        f2 = {**forge, "pulls": pulls,
              "workflow_runs": [x for x in forge["workflow_runs"]
                                if hist.hrand(seed, name, "run", x["run_id"], x.get("run_attempt", 1)) >= p]}
    elif name == "trail_drop05":
        events = [e for e in events if hist.hrand(seed, name, e["eventID"]) >= 0.05]
    elif name == "trail_delay15":
        events = [{**e, "eventTime": e["eventTime"] + int(hist.hrand(seed, name, e["eventID"]) * 900)} for e in events]
    return events, f2


def _evaluate_all(sem, worlds_, forges, seed, fault=None, configs=att.CONFIGS):
    """worlds_: cfg -> (W, R, H); forges: {'strict':..., 'permissive':...} (with workflow_runs)."""
    res, cache, roles_cache = {}, {}, {}
    extra = [("C3tol", "C3", 900), ("C4tol", "C4", 900)] if fault == "trail_delay15" else []
    for cfg_name, cfg, tol in [(c, c, 0) for c in configs] + extra:
        Wd, R, H = worlds_[cfg]
        forge = forges["permissive"] if cfg in ("C3p", "C3pnochk", "C2chk") else \
            forges["strict"] if cfg in ("C3", "C4", "C4sig", "C4drift") else None
        key = (id(Wd), id(forge))
        if key not in cache:
            uni = att.decode(Wd["events"], Wd["ci_role"])
            if fault in OBS_FAULTS:
                ev2, f2 = _obs_fault(fault, seed, Wd, forge if forge is not None else {"pulls": [], "workflow_runs": Wd["runs"]})
                obs = att.decode(ev2, Wd["ci_role"]) if ev2 is not Wd["events"] else uni
            else:
                f2, obs = forge, uni
            cache[key] = (uni, obs, f2)
        uni, obs, f2 = cache[key]
        use_forge = f2 if forge is not None else None
        ctx = att.Ctx(sem.logins, sem.owners, Wd["iam_users"], R=R, forge=use_forge,
                      runs=(use_forge["workflow_runs"] if use_forge is not None else None),
                      drift=Wd["drift"] if cfg in ("C4", "C4drift") else None)
        a = att.attribute(cfg, obs, ctx, tol=tol)
        truth = {e["eventID"]: tv for e, tv in zip(Wd["events"], Wd["truth"])}
        if id(H) not in roles_cache:
            roles_cache[id(H)] = hist.lv_roles(H)
        ro = roles_cache[id(H)]
        res[cfg_name] = att.evaluate(uni, a, truth, H.lv, sem.logins, H.instances if cfg != "C0" else {},
                                     roles_of=lambda lid, ro=ro: ro.get(lid, {}))
    return res


def job(env, sid, scenario, workdir, keep=None, faults=False):
    seed = hist.seed_for(sid, scenario)
    t0 = time.time()
    sem = hist.generate(sid, scenario, seed)
    env.k += 1
    tag = f"s{sid:03d}{scenario[:4]}{env.k}"
    Hp = hist.build(sem, "permissive")
    rp = os.path.join(workdir, f"{tag}_p")
    sha_p = hist.fast_import(Hp, rp)
    Rp = gitread.GitRepo(rp)
    if hist.SPECS[scenario]["features"] & STRICT_FEATURES:
        Hs = hist.build(sem, "strict")
        rs = os.path.join(workdir, f"{tag}_s")
        sha_s = hist.fast_import(Hs, rs)
        Rs = gitread.GitRepo(rs)
    else:
        Hs, sha_s, Rs, rs = Hp, sha_p, Rp, rp
    t_git = time.time() - t0
    out = {"sid": sid, "scenario": scenario, "seed": seed, "configs": {}, "logins": sem.logins, "roles": sem.roles,
           "mix_stats": hist.mix_stats(Hp)}
    W0 = worlds.run_c0(env, Hp, f"{tag}w0")
    W1 = worlds.run_gitops(env, Hp, sha_p, Rp, f"{tag}w1", "fixed", drift=False)
    W2 = worlds.run_gitops(env, Hp, sha_p, Rp, f"{tag}w2", "actor", drift=(Hs is Hp))
    W3 = W2 if Hs is Hp else worlds.run_gitops(env, Hs, sha_s, Rs, f"{tag}w3", "actor", drift=True)

    def forges(w2, w3):
        fs, fp = hist.forge_record(Hs, sha_s), hist.forge_record(Hp, sha_p)
        fs["workflow_runs"], fp["workflow_runs"] = w3["runs"], w2["runs"]
        return {"strict": fs, "permissive": fp}

    def plan(w1, w2, w3):
        return {"OWN": (w3, Rs, Hs), "C0": (W0, None, Hp), "C1": (w1, Rp, Hp), "C2a": (w2, Rp, Hp),
                "C2": (w2, Rp, Hp), "C2chk": (w2, Rp, Hp), "C3pnochk": (w2, Rp, Hp), "C3p": (w2, Rp, Hp),
                "C3": (w3, Rs, Hs), "C4sig": (w3, Rs, Hs), "C4drift": (w3, Rs, Hs), "C4": (w3, Rs, Hs)}
    F0 = forges(W2, W3)
    out["configs"] = _evaluate_all(sem, plan(W1, W2, W3), F0, seed)
    out["review"] = att.review_layer(F0["strict"], sem)
    if faults:
        out["fault_configs"] = {}
        for fn in OBS_FAULTS:
            out["fault_configs"][fn] = _evaluate_all(sem, plan(W1, W2, W3), F0, seed, fault=fn)
        for fn in DEPLOY_FAULTS:
            fk = {"rerun10_overlap": "rerun", "rerun15_fail05": "rerun_fail", "mergequeue": "mergequeue"}[fn]
            ab = {"rerun": "r", "rerun_fail": "x", "mergequeue": "q"}[fk]
            w1 = W1 if fk == "mergequeue" else worlds.run_gitops(env, Hp, sha_p, Rp, f"{tag}f{ab}1", "fixed", drift=False, fault=fk)
            w2 = worlds.run_gitops(env, Hp, sha_p, Rp, f"{tag}f{ab}2", "actor", drift=(Hs is Hp), fault=fk)
            w3 = w2 if Hs is Hp else worlds.run_gitops(env, Hs, sha_s, Rs, f"{tag}f{ab}3", "actor", drift=True, fault=fk)
            out["fault_configs"][fn] = _evaluate_all(sem, plan(w1, w2, w3), forges(w2, w3), seed, fault=fn)
            out.setdefault("fault_n_events", {})[fn] = {k: sum(1 for e in w["events"] if not e["readOnly"])
                                                        for k, w in (("w1", w1), ("w2", w2), ("w3", w3))}
    out["n_prs"] = len(Hp.prs)
    out["n_commits_p"] = len(Hp.nodes)
    out["n_events"] = {k: sum(1 for e in w["events"] if not e["readOnly"]) for k, w in
                       (("w0", W0), ("w1", W1), ("w2", W2), ("w3", W3))}
    out["drift_findings"] = sum(len(r["findings"]) for r in W3["drift"])
    out["timing"] = {"git": round(t_git, 2), "total": round(time.time() - t0, 2)}
    if keep is not None:
        os.makedirs(keep, exist_ok=True)
        for nm, Wd in (("C0", W0), ("C1", W1), ("C2", W2), ("C3C4", W3)):
            json.dump({"events": Wd["events"], "runs": Wd["runs"], "drift": Wd["drift"]},
                      open(os.path.join(keep, f"{tag}_trail_{nm}.json"), "w"), indent=1, default=str)
        json.dump(F0["strict"], open(os.path.join(keep, f"{tag}_forge_strict.json"), "w"), indent=1, default=str)
        json.dump(F0["permissive"], open(os.path.join(keep, f"{tag}_forge_permissive.json"), "w"), indent=1, default=str)
        truth_rows = [{"eventID": e["eventID"], "world": nm, "writers": Hh.lv[tv]["writers"],
                       "threats": Hh.lv[tv]["threats"]} for nm, Wd, Hh in (("C0", W0, Hp), ("C1", W1, Hp), ("C2", W2, Hp), ("C3C4", W3, Hs))
                      for e, tv in zip(Wd["events"], Wd["truth"]) if isinstance(tv, int)]
        json.dump(truth_rows, open(os.path.join(keep, f"{tag}_GROUND_TRUTH.json"), "w"), indent=1)
        import subprocess
        for src, nm in ((rp, "permissive"), (rs, "strict")):
            subprocess.run([hist.GIT, "-C", src, "bundle", "create", os.path.join(keep, f"{tag}_repo_{nm}.bundle"), "--all"],
                           capture_output=True, env=hist.git_env(src))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", type=int, default=0)
    ap.add_argument("--nparts", type=int, default=1)
    ap.add_argument("--semesters", type=int, default=200)
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--cells", default=",".join(hist.SCENARIOS), help="comma list; cell[:n_semesters]")
    ap.add_argument("--fault-cells", default="", help="cells whose first --fault-semesters sids also run faults")
    ap.add_argument("--fault-semesters", type=int, default=100)
    ap.add_argument("--out", default="results/parts")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    env = Env()
    fcells = set(x for x in a.fault_cells.split(",") if x)
    jobs = []
    for cell in a.cells.split(","):
        cell, _, n = cell.partition(":")
        n = int(n) if n else a.semesters
        jobs += [(s, cell) for s in range(a.first, a.first + n)]
    mine = jobs[a.part::a.nparts]
    fn = os.path.join(a.out, f"part{a.part:02d}.jsonl")
    done = set()
    if os.path.exists(fn):
        for line in open(fn):
            d = json.loads(line)
            done.add((d["sid"], d["scenario"]))
    tmp = tempfile.mkdtemp(prefix=f"tb{a.part:02d}_", dir=os.environ.get("TESTBED_TMP"))
    with open(fn, "a") as f:
        for sid, sc in mine:
            if (sid, sc) in done:
                continue
            wd = os.path.join(tmp, f"{sid}_{sc}")
            try:
                r = job(env, sid, sc, wd, faults=(sc in fcells and sid < a.first + a.fault_semesters))
            except Exception:
                r = {"sid": sid, "scenario": sc, "error": traceback.format_exc()[-3000:]}
            f.write(json.dumps(r, default=str) + "\n")
            f.flush()
            shutil.rmtree(wd, ignore_errors=True)
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
