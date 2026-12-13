# Pitfalls

Judgment calls learned the hard way that a test or rule can't fully catch. Add one
line of context and the date. If an entry can be turned into a check, do that and
remove it from here.

- 2026-12-07: Regenerating the synthetic data rewrites every PDF (embedded timestamps)
  even when nothing changed. Only `ground_truth.json` and `edc_export.csv` are compared;
  restore the PDFs afterwards (`git checkout -- data/synthetic`) instead of committing them.
- 2026-12-07: In the recorded susceptibility run, a status tick placed between Approved
  and Repeat was read as Approved, so 11 results were reported instead of held. Treat
  any change to status-mark reading as high risk (review rule EXT-2).
