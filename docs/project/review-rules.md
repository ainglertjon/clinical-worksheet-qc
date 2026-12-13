# Review rules

What a reviewer looks for before a push that changes behaviour. Brief the reviewer with
"Any change" plus the sections for each surface the diff touches. Each rule has an ID,
what goes wrong, and how to detect it. When a bug escapes, generalize an existing rule
or add one here, and prefer a test or gate that catches it mechanically.

## Any change

- **ANY-1 Silent success.** A failure path returns a default, an empty list or `None`
  instead of raising or flagging, so bad input looks clean.
  *Detect:* every `except`, every fallback value, every early return.
- **ANY-2 Untested branch.** A new condition has no test that would fail if it were wrong.
  *Detect:* for each new `if`/rule, name the test that covers it; revert the line and
  confirm the test fails.
- **ANY-3 Claim without evidence.** README or PR text states a result that no command in
  the repo reproduces.
  *Detect:* every number in docs traces to `evals/`, `--grade` or a test.

## Extraction and prompts (`extract.py`, `susceptibility/`, prompts, schemas)

- **EXT-1 Model decides what rules should.** A prompt asks Claude to judge pass/fail,
  report/exclude, or legality of a value that code could check.
  *Detect:* any decision word in a prompt (approve, valid, report, exclude).
- **EXT-2 Uncertainty dropped.** A field the model marked uncertain, or a mark that is
  ambiguous on the page (overwrites, straddled ticks, struck values), ends up extracted
  instead of held for review.
  *Detect:* follow `needs_review`/uncertain flags from response to final decision.
- **EXT-3 Recorded responses stale.** A prompt or schema change without a new cache key,
  so `--replay` silently serves answers to the old prompt.
  *Detect:* prompt version and schema are part of the response cache key.

## Rules and comparisons (`qc_rules.py`, `compare.py`, `crosscheck.py`)

- **RUL-1 Illegal value accepted.** A MIC (minimum inhibitory concentration) that is not
  a two-fold dilution in the drug's range, or a misread qualifier (`<` for `≤`), passes.
  *Detect:* tests with off-ladder values, out-of-range values and bare `<`/`>`.
- **RUL-2 Normalization hides a difference.** Normalizing before comparing makes two
  different values equal (case, whitespace, `<=0.03` vs `0.03`).
  *Detect:* a test pair that must stay different after normalization.
- **RUL-3 Wrong winner.** When worksheets are re-issued or replicates repeat, an older
  or unapproved value is used.
  *Detect:* tests with a superseded sheet and a Repeat replicate.

## Data and generators (`scripts/make_synthetic_data.py`, `susceptibility/synth`)

- **DAT-1 Answer key drift.** Generated data and the answer key disagree, or the key is
  edited by hand. *Detect:* the `synthetic-data` gate; key files change only with the
  generator.
- **DAT-2 Real-looking material.** Demo files that resemble a real organization's forms,
  IDs or staff. *Detect:* new names, IDs and layouts are invented and generic.

## Web page and CLI (`web/`, `web.py`, `cli.py`)

- **WEB-1 Key exposure.** An API key is logged, written to disk, put in a URL, or sent
  anywhere but the Anthropic API. *Detect:* every use of the key variable.
- **WEB-2 Unescaped content.** Text from a worksheet or a model response is inserted
  into the page as HTML. *Detect:* `innerHTML` and template strings with response data.
