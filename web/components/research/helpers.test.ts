import assert from "node:assert/strict";
import test from "node:test";
import {
  amount,
  percent,
  shiftDecimal,
  isAnnualOrTtm,
  issuerIds,
} from "./helpers";

test("normalizes explicit financial scales without a floating-point round trip", () => {
  assert.equal(amount("450", "million"), "450000000");
  assert.equal(amount("100", "million"), "100000000");
  assert.equal(amount("500", "million"), "500000000");
  assert.equal(amount("1.234567890123456789", "crore"), "12345678.90123456789");
  assert.equal(amount("9007199254740993", "ones"), "9007199254740993");
  assert.equal(amount("-0.000001", "million"), "-1");
  assert.equal(amount("2.5", "lakh"), "250000");
});

test("turns entered percentages into decimal rate assumptions exactly", () => {
  assert.equal(percent("5"), "0.05");
  assert.equal(percent("10.125"), "0.10125");
  assert.equal(percent("-.5"), "-0.005");
  assert.equal(percent("100"), "1");
  assert.equal(percent("-0"), "0");
  assert.equal(shiftDecimal("+000.0100", 0), "0.01");
});

test("rejects ambiguous, non-finite, and oversized numeric inputs", () => {
  for (const input of [
    "1,000",
    "1e6",
    "Infinity",
    "NaN",
    "",
    "--5",
    "100 dollars",
  ]) {
    assert.throws(() => amount(input, "million"));
  }
  assert.throws(() => amount("123456789123456789123456789123456789", "ones"));
});

test("eligible cash flow periods follow the annual and TTM fact contract", () => {
  assert.equal(
    isAnnualOrTtm({
      period_start: "2025-01-01",
      period_end: "2025-12-31",
      period_type: "duration",
    }),
    true,
  );
  assert.equal(
    isAnnualOrTtm({ period_start: "2024-01-01", period_end: "2024-12-31" }),
    true,
  );
  assert.equal(
    isAnnualOrTtm({ period_start: "2025-01-01", period_end: "2025-12-26" }),
    false,
  );
  assert.equal(
    isAnnualOrTtm({ period_start: "2025-01-01", period_end: "2025-12-30" }),
    false,
  );
  assert.equal(
    isAnnualOrTtm({
      period_start: "2025-01-01",
      period_end: "2025-12-30",
      fiscal_convention: "52_53_week",
    }),
    true,
  );
  assert.equal(
    isAnnualOrTtm({
      period_start: "2025-01-01",
      period_end: "2025-12-31",
      period_type: "instant",
    }),
    false,
  );
  assert.equal(
    isAnnualOrTtm({
      period_start: "2025-01-01",
      period_end: "2025-12-30",
      fiscal_convention: "TTM:derived",
    }),
    true,
  );
  assert.equal(
    isAnnualOrTtm({ period_start: "invalid", period_end: "invalid" }),
    false,
  );
});

test("limits comparison requests and de-duplicates issuer input", () => {
  assert.deepEqual(issuerIds("IN:ABC, US:123 IN:ABC\nUS:456"), [
    "IN:ABC",
    "US:123",
    "US:456",
  ]);
  assert.throws(() => issuerIds(" , "));
  assert.throws(() =>
    issuerIds(Array.from({ length: 26 }, (_, i) => `US:${i}`).join(",")),
  );
});
