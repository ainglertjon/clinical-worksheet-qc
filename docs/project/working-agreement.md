# Working agreement

How changes to clinical-worksheet-qc are planned, checked and merged. Most code here
is written with Claude; this file exists because "it works" from an agent (or a
person) is a claim, and a merge should rest on checks that were actually run and
read. Where a Claude session's general habits and this file disagree, this file wins.

## Who does what

| Role | Who | Decides or does |
|---|---|---|
| Owner | Jon Englert (@ainglertjon) | What gets built, answers to open questions, every merge |
| Engineering | Claude sessions and Jon | Investigates, builds, checks, opens pull requests (PRs) |

Claude recommends; the owner decides.

## Every change

1. **One concern per PR.** If the description needs "and also", split it.
2. **Branch from `main`** as `<type>/<short-name>`, where type is `feat`, `fix`,
   `refactor`, `docs`, `test`, `ci` or `chore`.
3. **Look before changing.** For anything non-trivial, read the code involved first and
   note what you learned in the PR if the diff doesn't show it.
4. **Build in small steps,** reading each step's diff before the next.
5. **Test at the lowest level that proves the change:** a unit test for a rule or
   parser, a pipeline test for anything that crosses modules.
6. **Run the gates:** `scripts/dev/gates.sh` on the committed change. It runs every
   check below, reads each result itself, and records a pass. The pre-push hook refuses
   a push without one.
7. **Review before pushing** any change to behaviour (code, rules, prompts, schemas, CI):
   a fresh reviewer looks for bugs in the classes listed in
   [review-rules.md](review-rules.md), each finding is verified against the code, and
   every real one is fixed. Documentation-only and test-only changes skip this and say so.
8. **Write the evidence into the PR's test plan:** for each item, how it was checked and
   what was seen. A bare checkmark counts as not done.
9. **Ask the owner before merging.** Every time.
10. **After the merge:** delete the branch, pull `main`, and if something was learned the
    hard way, add it to [pitfalls.md](pitfalls.md) or turn it into a check.

## The gates

`scripts/dev/gates.sh` runs, in order:

| Check | What it proves |
|---|---|
| `synthetic-data` | Regenerating the synthetic data reproduces the committed ground truth and EDC (electronic data capture) export exactly |
| `tests` | `pytest` exits 0 and reports at least one passed test |
| `smoke` | The offline pipeline (`--mock`) runs end to end and writes its reports |

A commit that only adds or edits documentation since content that already passed
skips these. Exit code 2 means the checks could not run; it is never treated as a pass.

Turn the hook on once per clone:

```bash
git config core.hooksPath scripts/githooks
```

## CI

GitHub Actions (`.github/workflows/ci.yml`) runs the same checks on every push and PR,
on Python 3.10 and 3.12. A PR merges only with CI green **and** a local gate record for
its head commit in the test plan.

## Ask the owner first

Even inside an approved task, one at a time:

- Merging any PR.
- Force-pushes, deleting branches other than your own merged one, rewriting history.
- Changes to secrets, the API key setup, repository settings, or the Pages workflow.
- Anything that spends real API money beyond a single eval run.
- Product decisions: recommend one option and say why; the owner picks.

Approval in plain language in chat is enough.

## Rules specific to this repo

- **Synthetic or public data only.** No real worksheets, results, form layouts or
  document numbers from any employer, ever. New demo data comes from the generators.
- **Never claim compliance.** "Audit trail inspired by 21 CFR Part 11", never "compliant"
  or "validated".
- **Mock results are never reported as accuracy.** `--mock` echoes ground truth; only a
  real or replayed Claude run produces numbers for the README.
- **Claude transcribes, rules decide.** Anything that must be correct or auditable lives
  in deterministic code with tests, not in a prompt.
