"""Required status check for the course review rule (strict regime).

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
