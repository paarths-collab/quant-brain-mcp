import { test } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { demoFinancials } from "../lib/demo";
import {
  money,
  rowsFor,
  periodOf,
  shortDate,
  monthLabel,
} from "../lib/financials";

test("synthetic fixtures stay explicitly synthetic and preserve separate periods", () => {
  const data = demoFinancials();
  assert.ok(
    data.rows.every(
      (row) =>
        row.snapshot?.provider === "synthetic_example" &&
        row.fact.entity_id.startsWith("DEMO:"),
    ),
  );
  assert.equal(rowsFor(data, "revenue", "quarterly").length, 8);
  assert.equal(rowsFor(data, "revenue", "annual").length, 2);
  assert.equal(
    rowsFor(data, "revenue", "annual").at(-1)?.normalized_value,
    "450000000",
  );
  assert.notEqual(
    periodOf(rowsFor(data, "revenue", "quarterly").at(-1)!),
    periodOf(rowsFor(data, "revenue", "annual").at(-1)!),
  );
});
test("abbreviated financial display preserves negative and missing values", () => {
  assert.equal(money("-706700000", "INR"), "−₹70.67Cr");
  assert.equal(money(null, "USD"), "—");
  assert.equal(money("0", "USD"), "$0");
  assert.equal(money("-3.14", "INR", "per_share"), "−₹3.14");
  assert.equal(money("12.5", "USD", "percent"), "12.5%");
  assert.equal(money("100", "USD", "count"), "100");
  assert.equal(money("1.25", "USD", "ratio"), "1.25×");
});
test("supported launcher cannot widen the dashboard network binding", () => {
  const result = spawnSync(
    process.execPath,
    ["scripts/run-next.mjs", "dev", "--hostname", "0.0.0.0"],
    { cwd: process.cwd(), encoding: "utf8" },
  );
  assert.notEqual(result.status, 0);
  assert.match(result.stderr, /loopback access only/);
});

test("period labels remain UTC across operator time zones", () => {
  assert.equal(shortDate("2025-03-31T23:59:00Z"), "31 Mar 2025");
  assert.equal(monthLabel("2025-03-31T23:59:00Z"), "Mar 25");
});
