"""Static files of the reference course repository (per team: CODEOWNERS differs)."""
import json

WORKFLOW = r"""# Team GitOps pipeline (reference course repository).
# Realism notes for the reference course repository:
#  * aws-actions/configure-aws-credentials: role-session-name defaults to "GitHubActions";
#    the action does not add session tags when it assumes a role with OIDC (web identity),
#    and GitHub "does not natively support AWS session tags".  The role session name is
#    therefore the only per-run identity channel that reaches CloudTrail besides the OIDC
#    `sub` claim (repo/ref/environment, not the person).
#  * github.actor is "the username of the user that triggered the initial workflow run".
#    For the push-to-main run created by merging a PR this is the person who merged (or a
#    bot such as github-merge-queue[bot]), NOT the PR author.
#  * Workflow expressions have no substring function, so the short SHA and the sanitised
#    actor are computed in a shell step.  STS RoleSessionName must match [\w+=,.@-]{2,64}.
name: gitops
on:
  pull_request:
    branches: [main]
  push:
    branches: [main]
  schedule:
    - cron: "0 6 * * 1"          # weekly drift check (the testbed runs it every 4 weeks)
  workflow_dispatch: {}

permissions:
  id-token: write                # required to request the GitHub OIDC token
  contents: read

concurrency:
  group: deploy-${{ github.ref }}
  cancel-in-progress: false      # applies are serialised, never cancelled

jobs:
  plan:
    if: github.event_name == 'pull_request'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - id: ident
        shell: bash
        run: |
          actor=$(printf '%s' "$GITHUB_ACTOR" | tr -c 'A-Za-z0-9_+=,.@-' '_')
          echo "session=$(printf 'gha-%s-%s' "$actor" "${GITHUB_SHA::7}" | cut -c1-64)" >> "$GITHUB_OUTPUT"
      - uses: aws-actions/configure-aws-credentials@v6
        with:
          role-to-assume: ${{ vars.PLAN_ROLE_ARN }}     # read-only; trust sub: repo:ORG/REPO:pull_request
          role-session-name: ${{ steps.ident.outputs.session }}
          aws-region: us-east-1
      - run: python tools/deploy.py plan

  apply:
    if: github.event_name == 'push' && github.ref == 'refs/heads/main'
    runs-on: ubuntu-latest
    environment: production        # trust sub: repo:ORG/REPO:environment:production
    steps:
      - uses: actions/checkout@v4
      - id: ident
        shell: bash
        run: |
          actor=$(printf '%s' "$GITHUB_ACTOR" | tr -c 'A-Za-z0-9_+=,.@-' '_')
          echo "session=$(printf 'gha-%s-%s' "$actor" "${GITHUB_SHA::7}" | cut -c1-64)" >> "$GITHUB_OUTPUT"
      - uses: aws-actions/configure-aws-credentials@v6
        with:
          role-to-assume: ${{ vars.APPLY_ROLE_ARN }}
          role-session-name: ${{ steps.ident.outputs.session }}   # C1 variant: omitted -> "GitHubActions"
          aws-region: us-east-1
      - run: python tools/deploy.py apply --sha "$GITHUB_SHA"

  drift:
    if: github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - id: ident
        shell: bash
        run: |
          actor=$(printf '%s' "$GITHUB_ACTOR" | tr -c 'A-Za-z0-9_+=,.@-' '_')
          echo "session=$(printf 'gha-%s-%s' "$actor" "${GITHUB_SHA::7}" | cut -c1-64)" >> "$GITHUB_OUTPUT"
      - uses: aws-actions/configure-aws-credentials@v6
        with:
          role-to-assume: ${{ vars.PLAN_ROLE_ARN }}
          role-session-name: ${{ steps.ident.outputs.session }}
          aws-region: us-east-1
      - run: python tools/deploy.py drift --report drift-report.json
      - uses: actions/upload-artifact@v4
        with: {name: drift-report, path: drift-report.json}
"""

BRANCH_POLICY_MD = """# Branch protection policy for `main` (course rule set)

Two regimes are emulated by the testbed.

| Setting | permissive (C1, C2) | strict (C3, C4) |
|---|---|---|
| Pull request required before merging | yes | yes |
| Require review from Code Owners | no | yes (CODEOWNERS: owner, partner owner or staff per path) |
| Required status check `check_reviews` | no | yes (owner of every touched module other than the author; partner owner or staff for own-module PRs) |
| Required approving reviews | 0 | 1 |
| Allowed merge methods | merge, squash, rebase | merge commit only |
| Allow force pushes to `main` | yes | no (rejected and logged) |
| Require signed commits | no | yes (C4 verifies signer == author) |
| Scheduled drift check | no | weekly (C4) |

`branch-protection.json` holds the machine-readable form used by the testbed forge.
"""

DEPLOY_STUB = r'''"""Course deployer entry point used by .github/workflows/gitops.yml (reference implementation).

It executes through the testbed's Deployer (testbed/emu.py), which issues one boto3 call per
changed attribute of modules/*/plan.json.  It has been exercised only against the moto
emulator (--emulate); pointing it at a real AWS account is untested.

  python tools/deploy.py plan  [--state .deploy-state.json]
  python tools/deploy.py apply --emulate [--state .deploy-state.json]
  python tools/deploy.py drift --emulate [--report drift-report.json]
Set TESTBED_PATH to the directory that contains the `testbed` package.
"""
import argparse, glob, json, os, sys


def declared(root="."):
    d = {}
    for f in sorted(glob.glob(os.path.join(root, "modules", "*", "plan.json"))):
        x = json.load(open(f))
        x.pop("~end", None)
        d.update(x)
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["plan", "apply", "drift"])
    ap.add_argument("--sha", default=os.environ.get("GITHUB_SHA", "local"))
    ap.add_argument("--state", default=".deploy-state.json")
    ap.add_argument("--report", default="drift-report.json")
    ap.add_argument("--emulate", action="store_true", help="run against moto (mock_aws) in-process")
    ap.add_argument("--namespace", default="team")
    a = ap.parse_args()
    want = declared()
    state = json.load(open(a.state)) if os.path.exists(a.state) else {"values": {}}
    if a.cmd == "plan":
        ch = {k: v for k, v in want.items() if json.dumps(state["values"].get(k)) != json.dumps(v)}
        print(json.dumps({"sha": a.sha, "changes": ch}, indent=1))
        return
    if not a.emulate:
        sys.exit("apply/drift are wired only to the emulator here; pass --emulate")
    sys.path.insert(0, os.environ.get("TESTBED_PATH", os.path.join(os.path.dirname(__file__), "..", "..")))
    os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
    import boto3
    from moto import mock_aws
    from testbed import emu
    with mock_aws():
        rec = emu.TrailRecorder()
        world = emu.AwsWorld(rec, boto3.session.Session())
        dep = emu.Deployer(world, a.namespace)
        n = dep.apply(want)
        if a.cmd == "apply":
            json.dump({"sha": a.sha, "values": dep.state, "ids": dep.ids}, open(a.state, "w"), indent=1, default=str)
            print(f"applied {n} changes; {sum(not e['readOnly'] for e in rec.events)} write events recorded")
        else:
            findings = []
            for k, v in sorted(want.items()):
                addr = k.rsplit(".", 1)[0]
                if k.endswith(".__resource__") or addr not in dep.ids:
                    continue
                live = dep.read_resource(addr).get(k.rsplit(".", 1)[1])
                if json.dumps(live) != json.dumps(v):
                    findings.append({"key": k, "declared": v, "live": live})
            json.dump({"sha": a.sha, "findings": findings}, open(a.report, "w"), indent=1)
            print(f"drift findings: {len(findings)}")


if __name__ == "__main__":
    main()
'''

CHECK_REVIEWS = r'''"""Required status check for the course review rule (strict regime).

GitHub CODEOWNERS can only require approval from ANY one listed owner of a path, so it cannot
express "the owner of each touched module other than the author".  This check enforces:
  (1) every touched module whose owner is not the PR author needs that owner's approval;
  (2) a PR that touches only the author's own module(s) needs approval from the designated
      partner owner (network<->compute, data<->identity) or from course staff.
Input: JSON with author, touched_modules, approvals (logins) and the team roster
(owners: module -> login).  Exit code 0 = rule satisfied.
"""
import json, sys

PARTNER = {"network": "compute", "compute": "network", "data": "identity", "identity": "data"}
STAFF = {"course-staff"}


def required(author, touched, owners):
    req = [{owners[m]} for m in sorted(touched) if owners[m] != author]
    if not req:
        req = [{owners[PARTNER[m]] for m in touched} - {author} | STAFF]
    return req            # list of alternatives sets; each set needs >= 1 approval


def satisfied(author, touched, owners, approvals):
    ap = set(approvals) - {author}
    return all(alt & ap for alt in required(author, touched, owners))


if __name__ == "__main__":
    d = json.load(open(sys.argv[1]))
    ok = satisfied(d["author"], d["touched_modules"], d["owners"], d["approvals"])
    print("review rule satisfied" if ok else "review rule NOT satisfied")
    sys.exit(0 if ok else 1)
'''


def template_files(owners, names):
    partner = {"network": "compute", "compute": "network", "data": "identity", "identity": "data"}
    co = ["# Owner, designated partner owner and course staff per module path.",
          "# GitHub requires approval from ANY ONE listed owner (author excluded); the stricter course",
          "# rule (the module owner when a non-owner edits it) is enforced by tools/check_reviews.py,",
          "# a required status check in the strict regime.",
          "* @course-staff"]
    for m in ["network", "compute", "data", "identity"]:
        co.append(f"/modules/{m}/ @{owners[m]} @{owners[partner[m]]} @course-staff")
    roster = {"students": [{"login": l, "name": names[l], "module": [m for m, o in owners.items() if o == l][0]}
                           for l in sorted(names)]}
    from .history import BRANCH_PROTECTION
    return {
        ".github/CODEOWNERS": "\n".join(co) + "\n",
        ".github/workflows/gitops.yml": WORKFLOW,
        ".github/branch-protection.json": json.dumps(BRANCH_PROTECTION, indent=2) + "\n",
        "docs/BRANCH_POLICY.md": BRANCH_POLICY_MD,
        "tools/deploy.py": DEPLOY_STUB,
        "tools/check_reviews.py": CHECK_REVIEWS,
        "team.json": json.dumps(roster, indent=2) + "\n",
        "README.md": "# Team cloud project (reference repository)\n\nFour student-owned Terraform modules "
                     "(network, compute, data, identity). Change infrastructure only through pull requests; "
                     "CI plans on PRs and applies on merge to main.\n",
    }
