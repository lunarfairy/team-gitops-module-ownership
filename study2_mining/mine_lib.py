"""Shared helpers for the Terraform team-ownership mining study (Study 2).
Identity merging, bot exclusion, log parsing and module-directory rules."""
import re, os, shutil, subprocess, collections

GIT = os.environ.get("GIT") or shutil.which("git") or "git"   # override with the GIT environment variable
GC = [GIT, "-c", "http.sslBackend=openssl", "-c", "core.longpaths=true", "-c", "core.quotepath=off"]
SEP = "\x1f"

# ---------------------------------------------------------------- bots
BOT_NAME = re.compile(
    r"\[bot\]|\bbot\b|-bot\b|_bot\b|(?<!tal)(?<!ab)(?<!ca)bot$|^bot|dependabot|renovate|github-actions?|github action|actions-user|"
    r"semantic-release|pre-commit|copilot|devin-ai|devin ai|mergify|imgbot|kodiak|snyk|release-please|"
    r"allcontributors|all-contributors|terraform-docs|whitesource|greenkeeper|azure pipelines|azure devops|"
    r"^jenkins\b|^svc[-_]|service[-_ ]account|automation|^auto$|^cloud deploy$|^deploy user$|^ci[-_ ]?user|"
    r"^gitlab-ci|^travis-ci|^circleci$|^atlantis$|^terraform-state$|^open-source-publish$|^public copy$|"
    r"^sync public container images$|^claude runner$", re.I)
BOT_EMAIL = re.compile(
    r"\[bot\]@|(^|[-_.+])bot@|dependabot|renovate|github-actions@|^action@github\.com$|^noreply@github\.com$|"
    r"^svc[-_]|^jenkins@|^ci@|^deploy@|^automation@|^build@|^actions@", re.I)

def is_bot(name, email):
    """Author is automation if its name or e-mail matches a bot signature (see BOT_NAME / BOT_EMAIL).
    Vendor e-mail domains (e.g. @circleci.com, @spacelift.io) are NOT treated as bots."""
    e = (email or "").strip().lower()
    local = e.split("@")[0]
    if BOT_NAME.search((name or "").strip()): return True
    if BOT_EMAIL.search(e): return True
    if e.endswith("@users.noreply.github.com") and re.search(r"\[bot\]$|-bot$", local): return True
    return False

# ---------------------------------------------------------------- identity merge
NOREPLY = re.compile(r"^(?:\d+\+)?([^@]+)@users\.noreply\.github\.com$", re.I)

def norm_name(n):
    n = n.lower().strip()
    n = re.sub(r"[^a-z0-9]", "", n)
    return n

def email_key(e):
    e = e.lower().strip()
    m = NOREPLY.match(e)
    if m:
        return "gh:" + m.group(1).lower()
    return "em:" + e

class UF:
    def __init__(self): self.p = {}
    def f(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]; x = self.p[x]
        return x
    def u(self, a, b):
        a, b = self.f(a), self.f(b)
        if a != b: self.p[max(a, b)] = min(a, b)

GENERIC_NAMES = {"root", "admin", "user", "ubuntu", "ec2user", "unknown", "localhost", "dev",
                 "developer", "terraform", "github", "git", "test", "me", "your name", "yourname"}
GENERIC_EMAIL = re.compile(r"^em:(root|admin|user|ubuntu|ec2-user|you|your\.?email|test)@", re.I)

def build_identities(pairs, merge=True):
    """pairs: iterable of (name, email). Returns dict (name,email)->identity id.
    merge=True links pairs sharing a lower-cased e-mail, a normalised name (>=4 chars,
    not generic) or a GitHub no-reply login equal to the normalised name / e-mail local part.
    merge=False: one identity per distinct lower-cased e-mail."""
    pairs = set(pairs)
    if not merge:
        return {(n, e): email_key(e) for n, e in pairs}
    uf = UF()
    for n, e in pairs:
        ek = email_key(e); nk = norm_name(n)
        node = ("p", n, e)
        if not GENERIC_EMAIL.match(ek):
            uf.u(node, ("e", ek))
        if len(nk) >= 4 and nk not in GENERIC_NAMES:
            uf.u(node, ("n", nk))
        # noreply login <-> name / local part
        if ek.startswith("gh:"):
            login = re.sub(r"[^a-z0-9]", "", ek[3:])
            if len(login) >= 4: uf.u(node, ("n", login))
        else:
            local = re.sub(r"[^a-z0-9]", "", ek[3:].split("@")[0])
            if len(local) >= 5 and local not in GENERIC_NAMES:
                uf.u(node, ("l", local))
                uf.u(("l", local), ("n", local))
    out = {}
    for n, e in pairs:
        out[(n, e)] = str(uf.f(("p", n, e)))
    # canonical small ids
    canon = {}
    for k, v in out.items():
        canon.setdefault(v, f"id{len(canon)}")
    return {k: canon[v] for k, v in out.items()}

# ---------------------------------------------------------------- log parsing
def parse_meta_log(raw):
    """Stage-1 log: %H %P %an %ae %cn %ce %at %ct %s separated by \x1f, one commit per line."""
    rows = []
    for line in raw.decode("utf-8", "replace").split("\n"):
        if not line: continue
        f = line.split(SEP)
        if len(f) < 9: continue
        h, p, an, ae, cn, ce, at, ct = f[:8]; s = SEP.join(f[8:])
        rows.append(dict(h=h, parents=p.split() if p else [], an=an, ae=ae, cn=cn, ce=ce,
                         at=int(at), ct=int(ct), s=s))
    return rows

PR_MERGE = re.compile(r"^Merge pull request #(\d+)")
PR_MERGE_GL = re.compile(r"^Merge branch .* into .*|^Merge (?:remote-tracking )?branch")
SQUASH = re.compile(r"\(#(\d+)\)\s*$")

# ---------------------------------------------------------------- module directories
EXCL_DIR = re.compile(r"(^|/)(examples?|samples?|tests?|testing|test-fixtures|fixtures|\.terraform|"
                      r"\.terragrunt-cache|\.github|\.gitlab|docs?|vendor|node_modules|_?archive[sd]?|"
                      r"deprecated|old|legacy-?archive|tmp|scratch)(/|$)", re.I)

def module_dirs_from_tree(paths):
    """paths: HEAD file list. A module directory = directory directly containing >=1 *.tf or *.tf.json
    file, not inside an excluded subtree (examples, tests, fixtures, docs, .terraform ...)."""
    mods = set()
    for p in paths:
        if p.endswith(".tf") or p.endswith(".tf.json"):
            d = os.path.dirname(p) or "."
            if d != "." and EXCL_DIR.search(d + "/"): continue
            mods.add(d)
    return mods

def make_file2mod(mods):
    """Map a path to its deepest enclosing module directory. The root module '.' claims only
    Terraform files located directly in the repository root."""
    mods = set(mods)
    cache = {}
    def f(path):
        if path in cache: return cache[path]
        d = os.path.dirname(path)
        res = None
        if d == "":
            if "." in mods and (path.endswith(".tf") or path.endswith(".tf.json") or path.endswith(".tfvars")):
                res = "."
        else:
            cur = d
            while cur:
                if cur in mods:
                    # files in excluded subdirs under a module (e.g. module/examples) are not module files
                    rel = d[len(cur):]
                    if rel and EXCL_DIR.search(rel + "/"): res = None
                    else: res = cur
                    break
                cur = os.path.dirname(cur)
        cache[path] = res
        return res
    return f

def gini(x):
    import numpy as np
    x = np.sort(np.asarray(x, float))
    n = len(x)
    if n == 0 or x.sum() == 0: return float("nan")
    if n == 1: return 0.0
    i = np.arange(1, n + 1)
    return float((2 * (i * x).sum() / (n * x.sum())) - (n + 1) / n)

def bus_factor(counts, thresh=0.5):
    """Smallest number of top contributors jointly holding > thresh of the commits."""
    import numpy as np
    c = np.sort(np.asarray(counts, float))[::-1]
    if c.sum() == 0: return 0
    cs = np.cumsum(c) / c.sum()
    return int(np.argmax(cs > thresh) + 1)
