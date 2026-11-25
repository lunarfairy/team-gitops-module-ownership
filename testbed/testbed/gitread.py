"""Reconstructor-side git access: reads the repository only through the git binary.

All commit objects (including unreachable ones, e.g. pre-force-push history that a
forge retains) are listed with `cat-file --batch-all-objects`; commits and the four
plan.json blobs per commit are read with `cat-file --batch` (3-4 git processes per
repository).  blame() reproduces `git blame` line semantics at attribute granularity
(validated against `git blame --line-porcelain`, see validate.py).
"""
import json, subprocess
from .history import GIT, git_env, parse_plan
from . import emu

MODS = emu.MODULES


def _batch(repo, queries):
    p = subprocess.run([GIT, "-C", repo, "cat-file", "--batch"], input=("\n".join(queries) + "\n").encode(),
                       capture_output=True, env=git_env(repo))
    out, i, res = p.stdout, 0, []
    for q in queries:
        j = out.index(b"\n", i)
        hdr = out[i:j].decode()
        i = j + 1
        if hdr.endswith("missing"):
            res.append(None)
            continue
        size = int(hdr.split()[2])
        res.append(out[i:i + size])
        i += size + 1
    return res


class GitRepo:
    def __init__(self, repo):
        self.repo = repo
        env = git_env(repo)
        p = subprocess.run([GIT, "-C", repo, "cat-file", "--batch-all-objects", "--batch-check"],
                           capture_output=True, text=True, env=env)
        shas = [l.split()[0] for l in p.stdout.splitlines() if l.split()[1] == "commit"]
        raws = _batch(repo, shas)
        self.c = {}
        for s, raw in zip(shas, raws):
            txt = raw.decode()
            head, _, msg = txt.partition("\n\n")
            parents, author, committer = [], None, None
            for line in head.splitlines():
                if line.startswith("parent "):
                    parents.append(line[7:])
                elif line.startswith("author "):
                    author = _ident(line[7:])
                elif line.startswith("committer "):
                    committer = _ident(line[10:])
            trailers = []
            for line in msg.splitlines():
                if line.startswith("Co-authored-by: "):
                    nm, em = line[16:].rsplit(" <", 1)
                    trailers.append(em.rstrip(">").strip())
            self.c[s] = {"parents": parents, "author": author, "committer": committer, "msg": msg,
                         "coauthors": trailers}
        q = [f"{s}:modules/{m}/plan.json" for s in shas for m in MODS]
        blobs = _batch(repo, q)
        self.snap = {}
        for k, s in enumerate(shas):
            d = {}
            for j, m in enumerate(MODS):
                b = blobs[k * len(MODS) + j]
                if b:
                    d.update(parse_plan(b.decode()))
            self.snap[s] = d
        p = subprocess.run([GIT, "-C", repo, "for-each-ref", "--format=%(objectname) %(refname)"],
                           capture_output=True, text=True, env=env)
        self.refs = {l.split()[1]: l.split()[0] for l in p.stdout.splitlines()}
        self._origin, self._mh = {}, {}
        self._reach = None

    def resolve(self, prefix):
        hits = [s for s in self.c if s.startswith(prefix)]
        return hits[0] if len(hits) == 1 else None

    def modhash(self, sha, mod):
        k = (sha, mod)
        if k not in self._mh:
            self._mh[k] = hash(tuple(sorted((a, json.dumps(v)) for a, v in self.snap[sha].items()
                                            if emu.module_of_key(a) == mod)))
        return self._mh[k]

    def blame(self, sha, key):
        """Commit that introduced line `key: value` as seen at `sha`, with git blame's
        semantics: (1) if a parent has an identical file blob, the whole file is passed
        to the first such parent; (2) otherwise each line goes to the first parent that
        holds an identical line (plan.json lines are unique and sorted, so the diff LCS
        is exactly the set of shared lines); (3) remaining lines are blamed on the commit."""
        if key not in self.snap.get(sha, {}):
            return None
        mod = emu.module_of_key(key)
        cur, path = sha, []
        while True:
            memo = self._origin.get((cur, key))
            if memo is not None:
                res = memo
                break
            val, ps, nxt = self.snap[cur][key], self.c[cur]["parents"], None
            h = self.modhash(cur, mod)
            for p in ps:
                if self.modhash(p, mod) == h:
                    nxt = p
                    break
            if nxt is None:
                for p in ps:
                    if key in self.snap[p] and json.dumps(self.snap[p][key]) == json.dumps(val):
                        nxt = p
                        break
            path.append(cur)
            if nxt is None:
                res = cur
                break
            cur = nxt
        for c in path:
            self._origin[(c, key)] = res
        return res

    def first_parent_chain(self, ref="refs/heads/main"):
        out, cur = [], self.refs.get(ref)
        while cur:
            out.append(cur)
            ps = self.c[cur]["parents"]
            cur = ps[0] if ps else None
        return out

    def reachable(self, ref="refs/heads/main"):
        if self._reach is None:
            seen, st = set(), [self.refs[ref]]
            while st:
                s = st.pop()
                if s in seen:
                    continue
                seen.add(s)
                st.extend(self.c[s]["parents"])
            self._reach = seen
        return self._reach


def _ident(s):
    # "Name <email> 1788771600 +0000"
    nm, rest = s.split(" <", 1)
    em, rest = rest.split("> ", 1)
    return {"name": nm, "email": em, "time": int(rest.split()[0])}
