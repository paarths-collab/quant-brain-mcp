# Financial-fact contract fixtures

`cases.json` is a data-driven suite for the financial-fact contract described in
`docs/fact-contract.md`. `tests/test_fact_contract_fixtures.py` builds each case's
`FinancialFact` objects, runs the engine in `core/fact_engine.py`, and checks one of two things:

- a computed `value` (decimal string), any `difference_value` for `compare_periods`, the
  `inputs_echo` rows, and any `warnings_contain` fragments; or
- a refusal with the exact `error_code`.

The suite also checks that every calculation error code in `ERROR_CODES` (all codes except
`provider_*`) is refused by at least one case.

## This is synthetic data

Every entity (`SYNTH-*`), value, filing, source, FX rate and timestamp was invented for the
suite. The file declares `"synthetic": true` and carries a `note` field, and the test enforces
both. Nothing here describes a real company, filing, market or provider.

It is a contract test, not an accuracy benchmark. A passing run shows that the engine behaves
as documented on these inputs. It does not show that any real figure is correct, that any
provider's data is right, or that the engine is accurate across real-world filings.

## Case format

```json
{
  "id": "snake_case_unique_id",
  "description": "One sentence on what the case pins, with the hand arithmetic.",
  "operation": "ratio | difference | pct_change | compare_periods | coverage",
  "facts": [ { every FinancialFact field, e.g. id, entity_id, metric, value, scale, kind,
               currency, raw_value, raw_unit, period_start, period_end, fiscal_convention,
               basis, available_at, source_id, source_locator } ],
  "as_of": "aware ISO-8601 datetime, or null",
  "policy": null | { "fx_rates": {"USD->INR": "83.5"}, "source": "...", "as_of": "aware ISO-8601" },
  "expect": {
    "result": "computed | refused",
    "value": "decimal string (computed; null for an empty coverage)",
    "error_code": "one of ERROR_CODES (refused)",
    "difference_value": "compare_periods only: the difference string",
    "counts": {"total", "with_value", "missing"} (coverage only),
    "inputs_echo": [ {"fact_id": "...", "raw_value": "...", "raw_unit": "...", ...} ],
    "warnings_contain": ["optional substring"]
  }
}
```

Coverage cases take `"facts"` only; `value` is the coverage ratio truncated to six places, or
`null` for an empty list. `compare_periods` returns `value` for `pct_change` and
`difference_value` for `difference`. Refused cases use `"inputs_echo": []`.

## Adding a case

1. Work out the expected value by hand (or in a scratch `Decimal` calculation) from the raw
   numbers. Do not copy the engine's output. If the engine disagrees, treat that as a finding to
   investigate, not a reason to change the expectation.
2. Give every fact all the `FinancialFact` fields. Use `"value": null` plus a `missing_reason`
   for a missing value. A confirmed zero is `"value": "0"` with no `missing_reason`.
3. Add the case to `cases.json` with a unique `id` and a description that states the arithmetic.
4. Run `.venv/bin/python -m pytest -q tests/test_fact_contract_fixtures.py tests/test_fact_engine.py`.

Do not put real company data, real filings, real FX quotes, credentials, or local paths in this
directory.
