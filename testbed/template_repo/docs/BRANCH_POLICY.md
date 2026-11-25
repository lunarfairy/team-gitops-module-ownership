# Branch protection policy for `main` (course rule set)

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
