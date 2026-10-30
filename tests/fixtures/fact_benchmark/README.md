# Fact benchmark fixtures (synthetic)

These files exercise the loader and scorer in `core/fact_benchmark.py` and
`scripts/dev/score_fact_benchmark.py`. They are **synthetic**. Every company
(`SYNTH-A` to `SYNTH-D`), value, period, evidence id, and calculation id was
invented for testing. The question file declares `"synthetic": true`, and the
scorer propagates that flag into its output.

**These are not results.** The answers file is a pretend system written by hand
to cover each scoring path: correct answers, a wrong value, an over-refusal, a
missing answer, and an answer without a derivation. A score computed from these
files says nothing about any model, provider, filing, or company. It only shows
that the scorer counts what it is meant to count.

Contents:

- `example_questions.json`: 8 questions. Dev has 6 across SYNTH-A, SYNTH-B and
  SYNTH-C (5 answerable, 1 `must_refuse` basis mismatch). Heldout has 2 for
  SYNTH-D (1 answerable, 1 `must_refuse` as-of exclusion). One dev question
  carries `disagreement: true`.
- `example_answers.json`: a pretend system's answers. `heldout-d-debt-ratio` has
  no entry, which the scorer counts as a missing answer.

The real question set will be authored and adjudicated separately. Its
companies, periods and values must not be copied from these synthetic files.
