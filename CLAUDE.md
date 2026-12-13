# Notes for Claude sessions

Before changing anything here, read:

- [docs/project/working-agreement.md](docs/project/working-agreement.md): how every change
  is branched, checked, reviewed and merged. The owner approves every merge.
- [docs/project/review-rules.md](docs/project/review-rules.md): what to look for before a push.
- [docs/project/pitfalls.md](docs/project/pitfalls.md): things learned the hard way.

Run the checks with `scripts/dev/gates.sh` on a clean, committed tree; it reads each
result itself. Never judge a check from piped output, and never push with `--no-verify`.
Enable the pre-push hook once per clone: `git config core.hooksPath scripts/githooks`.

This repo holds synthetic data only. Never add real worksheets, results, form layouts
or names from any employer or study.
