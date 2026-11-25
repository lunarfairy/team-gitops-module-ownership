"""Validation of the fast-import histories against git porcelain.

For a set of (semester, scenario, regime) histories, the same History is replayed with
real porcelain commands - `git switch -c`, `git commit`, `git merge --no-ff`,
`git merge --squash` + `git commit`, `git rebase --force-rebase` (GitHub always rewrites committer/SHAs) + `git merge --ff-only`, and
`git commit-tree` + `git reset --hard` for the force-pushed rewrite - with the same
identities and dates.  The check is commit-SHA equality for every node (which implies
identical trees, parents, identities, dates and messages).  It also compares
gitread.GitRepo.blame with `git blame --line-porcelain` on sampled commits, and checks
that strict == permissive histories for scenarios where the policy cannot change history.
Usage: python -m testbed.validate --out validation
"""
import argparse, json, os, random, shutil, subprocess, time
from . import history as hist, gitread, emu

G = hist.GIT


def rmtree(path):
    """shutil.rmtree that also removes git's read-only object files on Windows."""
    import stat
    def onerr(func, pth, exc):
        os.chmod(pth, stat.S_IWRITE)
        func(pth)
    if os.path.exists(path):
        shutil.rmtree(path, onerror=onerr)


def _env(repo, author=None, adate=None, committer=None, cdate=None):
    e = hist.git_env(repo)
    if author:
        e.update(GIT_AUTHOR_NAME=author[0], GIT_AUTHOR_EMAIL=author[1], GIT_AUTHOR_DATE=f"@{adate} +0000")
    if committer:
        e.update(GIT_COMMITTER_NAME=committer[0], GIT_COMMITTER_EMAIL=committer[1], GIT_COMMITTER_DATE=f"@{cdate} +0000")
    return e


def g(repo, *args, env=None, check=True):
    p = subprocess.run([G, "-C", repo, *args], capture_output=True, text=True, env=env or hist.git_env(repo))
    if check and p.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {p.stderr[:500]}")
    return p.stdout.strip()


def write_files(repo, files):
    for path, content in files.items():
        fp = os.path.join(repo, *path.split("/"))
        os.makedirs(os.path.dirname(fp), exist_ok=True)
        with open(fp, "wb") as f:
            f.write(content.encode())


def replay(H, repo):
    rmtree(repo)
    os.makedirs(repo)
    g(repo, "init", "-q", "-b", "main")
    g(repo, "config", "core.autocrlf", "false")
    g(repo, "config", "core.longpaths", "true")
    msgf = os.path.join(os.path.dirname(repo), os.path.basename(repo) + ".msg")
    sha, ncalls = {}, [0]

    def commit_files(n, files, extra=()):
        write_files(repo, files)
        g(repo, "add", "-A")
        open(msgf, "wb").write(n.msg.encode())
        g(repo, "commit", "-q", "--cleanup=verbatim", "--allow-empty", "-F", msgf, *extra,
          env=_env(repo, n.author, n.adate, n.committer, n.cdate))
        ncalls[0] += 3
        return g(repo, "rev-parse", "HEAD")

    done_rebase = set()
    pr_branch_made = set()
    for mark in sorted(H.nodes):
        n = H.nodes[mark]
        if n.kind == "initial":
            sha[mark] = commit_files(n, hist.files_for(n, H, full=True))
        elif n.kind == "pr":
            br = f"pr-{n.pr}"
            if n.pr not in pr_branch_made:
                g(repo, "switch", "-q", "-c", br, sha[n.parents[0]])
                pr_branch_made.add(n.pr)
            else:
                g(repo, "switch", "-q", br)
            old = hist.files_for(H.nodes[n.parents[0]], H, full=True)
            new = hist.files_for(n, H, full=True)
            sha[mark] = commit_files(n, {p: c for p, c in new.items() if old.get(p) != c})
        elif n.kind == "merge":
            g(repo, "switch", "-q", "main")
            assert g(repo, "rev-parse", "HEAD") == sha[n.parents[0]]
            open(msgf, "wb").write(n.msg.encode())
            g(repo, "merge", "-q", "--no-ff", "--cleanup=verbatim", "-F", msgf, f"pr-{n.pr}",
              env=_env(repo, n.author, n.adate, n.committer, n.cdate))
            sha[mark] = g(repo, "rev-parse", "HEAD")
        elif n.kind == "squash":
            g(repo, "switch", "-q", "main")
            g(repo, "merge", "-q", "--squash", f"pr-{n.pr}", env=_env(repo, n.author, n.adate, n.committer, n.cdate))
            open(msgf, "wb").write(n.msg.encode())
            g(repo, "commit", "-q", "--cleanup=verbatim", "-F", msgf, env=_env(repo, n.author, n.adate, n.committer, n.cdate))
            sha[mark] = g(repo, "rev-parse", "HEAD")
        elif n.kind == "rebase":
            if n.pr in done_rebase:
                continue
            done_rebase.add(n.pr)
            series = [m for m in sorted(H.nodes) if H.nodes[m].kind == "rebase" and H.nodes[m].pr == n.pr]
            g(repo, "switch", "-q", "main")
            before = g(repo, "rev-parse", "HEAD")
            g(repo, "switch", "-q", "-c", f"tmp-{n.pr}", f"pr-{n.pr}")
            g(repo, "rebase", "-q", "--force-rebase", "main", env=_env(repo, committer=n.committer, cdate=n.cdate))
            g(repo, "switch", "-q", "main")
            g(repo, "merge", "-q", "--ff-only", f"tmp-{n.pr}")
            new = g(repo, "rev-list", "--reverse", f"{before}..HEAD").split()
            for m, s in zip(series, new):
                sha[m] = s
            if len(new) != len(series):
                sha[series[-1]] = "LENGTH-MISMATCH"
        elif n.kind == "rewritten":
            tree = g(repo, "rev-parse", f"{sha[n.orig]}^{{tree}}")
            open(msgf, "wb").write(n.msg.encode())
            args = ["commit-tree", tree]
            for p in n.parents:
                args += ["-p", sha[p]]
            sha[mark] = g(repo, *args, "-F", msgf, env=_env(repo, n.author, n.adate, n.committer, n.cdate))
            if mark == H.main or all(H.nodes[x].kind != "rewritten" for x in H.nodes if x > mark):
                g(repo, "switch", "-q", "main")
                g(repo, "reset", "-q", "--hard", sha[mark])     # receiving the force-push
    os.remove(msgf) if os.path.exists(msgf) else None
    return sha


def blame_check(repo, R, rng, n_commits=6):
    tot = bad = 0
    for s in rng.sample(sorted(R.c), min(n_commits, len(R.c))):
        for mod in emu.MODULES:
            p = subprocess.run([G, "-C", repo, "blame", "--line-porcelain", s, "--", f"modules/{mod}/plan.json"],
                               capture_output=True, text=True, env=hist.git_env(repo))
            cur = None
            for line in p.stdout.splitlines():
                tok = line.split(" ")[0]
                if len(tok) == 40 and all(c in "0123456789abcdef" for c in tok):
                    cur = tok
                elif line.startswith("\t"):
                    l = line[1:].strip()
                    if l.startswith('"') and not l.startswith('"~end'):
                        k = json.loads(l.split(":", 1)[0])
                        tot += 1
                        bad += R.blame(s, k) != cur
    return tot, bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="validation")
    ap.add_argument("--sids", default="0,1")
    ap.add_argument("--scenarios", default=",".join(hist.SCENARIOS))
    ap.add_argument("--work", default=os.environ.get("TESTBED_TMP", "vwork"))
    ap.add_argument("--tag", default="all")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    work = os.path.abspath(os.path.join(a.work, "vw"))
    rows, rng = [], random.Random(7)
    for sid in [int(x) for x in a.sids.split(",")]:
        for sc in a.scenarios.split(","):
            seed = 1_000_003 * (sid + 1) + hist.SCENARIOS.index(sc)
            sem = hist.generate(sid, sc, seed)
            shas = {}
            for reg in ("permissive", "strict"):
                H = hist.build(sem, reg)
                fi = os.path.join(work, f"{sid}_{sc}_{reg}_fi")
                rmtree(fi)
                sha_fi = hist.fast_import(H, fi)
                shas[reg] = sha_fi
                if reg == "strict" and sc not in ("squash", "rebase"):
                    rows.append({"sid": sid, "scenario": sc, "regime": reg, "check": "strict_equals_permissive",
                                 "ok": shas["strict"] == shas["permissive"], "n_nodes": len(sha_fi)})
                    rmtree(fi)
                    continue
                t = time.time()
                po = os.path.join(work, f"{sid}_{sc}_{reg}_po")
                sha_po = replay(H, po)
                eq = sum(sha_po.get(m) == s for m, s in sha_fi.items())
                kinds = sorted({n.kind for n in H.nodes.values()})
                R = gitread.GitRepo(po)
                tot, bad = blame_check(po, R, rng)
                rows.append({"sid": sid, "scenario": sc, "regime": reg, "check": "porcelain_sha_equality",
                             "ok": eq == len(sha_fi), "n_nodes": len(sha_fi), "n_equal": eq, "kinds": kinds,
                             "blame_lines": tot, "blame_mismatch": bad, "seconds": round(time.time() - t, 1)})
                print(json.dumps(rows[-1]), flush=True)
                rmtree(fi)
                rmtree(po)
    json.dump(rows, open(os.path.join(a.out, f"porcelain_validation_{a.tag}.json"), "w"), indent=1)
    rmtree(work)


if __name__ == "__main__":
    main()
