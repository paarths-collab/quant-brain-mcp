# Evaluation and benchmark scorecard

Quant Brain separates three questions that are often incorrectly collapsed into
one score:

1. **Did the system run?** Measure latency, completion, tool failures, source
   retrieval failures, and cost.
2. **Is the report internally traceable?** Measure citations, verified-claim
   coverage, calculation methods, publication dates, and source retrieval.
3. **Is the conclusion correct?** Use fixed datasets and independent human or
   programmatic labels. A model reviewing itself is not ground truth.

Run the deterministic scorecard against an exported `ResearchReport`:

```bash
python scripts/dev/evaluate_research_report.py report.json \
  --labels labels.json \
  --latency-ms 182000 \
  --estimated-cost-usd 0.00
```

The optional labels file is deliberately small and reviewable:

```json
{
  "expected_outcome": "mixed",
  "claim_support": {"company_c1": true, "quant_c2": false},
  "calculation_correctness": {"quant_c2": false}
}
```

## Metrics to publish

| Group | Metrics |
|---|---|
| Report integrity | citation coverage, verified-claim coverage, calculation-method coverage, publication-date coverage, source diversity |
| Evidence | retrieved-source coverage (retrieved / all cited web sources), attempted-source success rate (retrieved / attempted), failed-source citation rate, independently labelled claim-support accuracy |
| Quant accuracy | fixed arithmetic cases, calculation accuracy, unit correctness, benchmark alignment, look-ahead leakage checks |
| Reliability | job completion rate, tool-call success rate, cancellation success, timeout rate, malformed-output recovery |
| Performance | median and p95 job latency, role latency, MCP-call latency, model invocations, estimated cost per report |
| Decision quality | outcome match on adjudicated cases, abstention accuracy when evidence is insufficient, unsupported-claim rate |
| Historical strategies | out-of-sample return, Sharpe, Sortino, maximum drawdown, turnover and costs versus an explicit benchmark |

`retrieved_source_coverage` divides by every cited `http(s)` source, so a cited
source with no retrieval record (news, market data and other types are never
fetched), a `failed` record, or a `not_attempted` record counts against it. When
cited web sources exist but none was retrieved it is `0.0`; it is `null` only
when no web source is cited. `attempted_source_success_rate` is retrieved sources
divided by sources whose record status is `retrieved` or `failed`, and is `null`
when nothing was attempted. The two are published separately because one
retrieved filing plus one unfetched news URL gives coverage `0.5` and attempted
success `1.0`. The `automatic.source_retrieval_counts` block carries the sample
sizes: `cited_web_sources`, `retrieved`, `failed`, `not_attempted` and
`no_retrieval_record`, which sum to `cited_web_sources`. A record whose status
is missing or unrecognised is bucketed as `not_attempted`. Each cited source is
counted once however many claims cite it, and records for uncited evidence or
`urn:` tool evidence do not affect the counts.

`metric_version` is `1.1`. Version `1.0` computed `retrieved_source_coverage`
only over cited sources that had a retrieval record, silently dropping cited
sources lacking one, so its values are not comparable with `1.1`.

Every percentage must include its sample size. Publish results by dataset version,
model, reasoning level, market-data snapshot, code commit, and evaluation date.
Do not combine these into one opaque “AI accuracy” number.

## Initial benchmark set

Start with at least 30 frozen cases:

- 10 deterministic calculation cases with hand-checked answers and units.
- 5 stale, missing, conflicting, or delayed market-data cases.
- 5 filing/news cases with independently labelled claim-to-source support.
- 5 adversarial cases containing prompt injection or unsupported certainty.
- 5 failure cases covering provider errors, timeouts, cancellation and malformed
  agent output.

For strategy claims, use expanding-window or rolling walk-forward evaluation,
include delisted instruments where available, freeze the investable universe at
each historical date, model fees and slippage, and compare with a declared index
and simple equal-weight baseline. A single 70/30 holdout is a useful regression
test, not a sufficient public performance benchmark.

## Fact benchmark scorer

`src/quant_brain/core/fact_benchmark.py` validates a question file and a system's answers, then
scores them per split. Run it with:

```
.venv/bin/python scripts/dev/score_fact_benchmark.py --questions Q.json --answers A.json [--json OUT]
```

The module ships no questions and no results. The fixtures in
`tests/fixtures/fact_benchmark/` are synthetic and exist only to test the code.

- Questions are adjudicated before any model run. Each question has a split
  (`dev`, `heldout`, `release`), a kind (`answerable` or `must_refuse`), an
  expected value with a tolerance, an expected error code for refusals, required
  evidence ids, and reviewer ids (never email addresses).
- Each question's expected value is an ASCII plain decimal string (`-?[0-9]+(.[0-9]+)?`,
  at most 200 characters). Every answerable question must carry a `unit`. Tolerance
  is `absolute` or `relative`; relative tolerance is scaled by the absolute expected
  value, so zero expected with relative tolerance requires an exact match.
- A company may appear in only one split. Names are normalised with NFKC, format
  characters (zero-width spaces, soft hyphens) removed, casefolded, punctuation
  turned into spaces, and trailing corporate suffixes (inc, corp, ltd, plc, pvt,
  llc and their long forms) dropped. Each question's optional `aliases` list joins
  the same check. Unlisted aliases are NOT detected: `Tata Consultancy Services`
  and `TCS` are unrelated names unless the question declares `TCS` as an alias.
  Dotted acronyms (`A.C.M.E.`) are also not matched to `ACME`.
- Every split that is present needs at least one `must_refuse` question.
- JSON is read as strict UTF-8. `NaN`, `Infinity` and duplicate object keys are
  rejected. Files nested too deeply to parse produce a clean error.
- The scaffold does not enforce the 60-question size, the 10-company minimum or
  the presence of a heldout split. Those are properties of the authored set and
  must be checked when it is written.
- A question with no answer counts as no answer. It lowers coverage and recall
  and is never skipped.
- Metrics are reported as numerator, denominator and ratio. A zero denominator
  gives `null`, not 0 or 1. Metrics: `arithmetic_correctness`,
  `compatible_fact_precision`, `required_evidence_recall`, `correct_refusal`,
  `over_refusal_rate`, `answerable_abstention_rate`, `useful_answer_coverage`,
  `unsupported_numeric_conclusions` and `supported_claim_rate`.
- `answerable_abstention_rate` counts answerable questions that were refused, errored
  or missing, over all answerable questions in the split.
- `claims_supported` is self-reported by the system and is not checked by the scorer.
  `supported_claim_rate` is only as trustworthy as that field. Unassessed (null)
  claims count as not supported and are reported separately.
- `refuse_everything_guard` fails a split that has answerable questions and no
  correct answer.
- `precision_gate.status` is `not_passed` when the abstention rate exceeds the
  `BLANKET_REFUSAL_THRESHOLD` of 0.5, or when the guard fails. It is `undetermined`
  when nothing was answered. `not_blocked` only means no blanket-abstention rule
  fired. It is not a success verdict, and this scorer sets no precision threshold.
- A top-level `"synthetic": true` in the question file is copied into the output.
- Exit codes: `0` scored; `1` invalid, unreadable or unwritable input or output,
  with a single `error:` line on stderr; `2` usage error from argparse.
