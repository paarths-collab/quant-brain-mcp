/** Exact base-10 conversion for values sent to the Decimal-based MCP engine. */
export const scales = {
  ones: 0,
  thousand: 3,
  lakh: 5,
  million: 6,
  crore: 7,
  billion: 9,
} as const;
export type Scale = keyof typeof scales;

export function shiftDecimal(value: string, power: number): string {
  const text = value.trim();
  if (text.length > 60 || !/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(text)) {
    throw new Error(
      "Enter a plain decimal number without commas or an exponent.",
    );
  }
  const negative = text.startsWith("-");
  const unsigned = text.replace(/^[+-]/, "");
  const [whole = "", fraction = ""] = unsigned.split(".");
  const digits = (whole || "0") + fraction;
  if (digits.replace(/^0+|0+$/g, "").length > 30)
    throw new Error("Use at most 30 significant digits.");
  const point = (whole || "0").length + power;
  const shifted =
    point <= 0
      ? `0.${"0".repeat(-point)}${digits}`
      : point >= digits.length
        ? digits + "0".repeat(point - digits.length)
        : `${digits.slice(0, point)}.${digits.slice(point)}`;
  let [integer, decimal = ""] = shifted.split(".");
  integer = integer.replace(/^0+(?=\d)/, "");
  decimal = decimal.replace(/0+$/, "");
  const answer = integer + (decimal ? `.${decimal}` : "");
  return negative && /[1-9]/.test(answer) ? `-${answer}` : answer;
}

export function amount(value: string, scale: Scale): string {
  return shiftDecimal(value, scales[scale]);
}
export function percent(value: string): string {
  return shiftDecimal(value, -2);
}
export function previewAmount(value: string, scale: Scale): string {
  try {
    return amount(value, scale);
  } catch {
    return "Enter a valid amount";
  }
}
export function formatNumber(
  value: string | number | null | undefined,
): string {
  if (value === null || value === undefined || value === "")
    return "Not available";
  const number = Number(value);
  return Number.isFinite(number)
    ? new Intl.NumberFormat("en", { maximumFractionDigits: 2 }).format(number)
    : String(value);
}
export function humanize(value: string): string {
  return value
    .replace(/_/g, " ")
    .replace(/^./, (letter) => letter.toUpperCase());
}
export function friendlyStatus(value: string): string {
  return (
    (
      {
        holding: "All rules met",
        breached: "Threshold crossed",
        incomplete: "Insufficient evidence",
        met: "Met",
        pass: "Pass",
        fail: "Fail",
        unknown: "Unknown",
        not_due: "Not due",
        missed: "Missed",
      } as Record<string, string>
    )[value] || humanize(value)
  );
}
export function issuerIds(value: string): string[] {
  const ids = [
    ...new Set(
      value
        .split(/[\s,]+/)
        .map((item) => item.trim())
        .filter(Boolean),
    ),
  ];
  if (!ids.length || ids.length > 25)
    throw new Error("Enter between 1 and 25 stored issuer IDs.");
  return ids;
}
export function isAnnualOrTtm(fact: {
  period_start?: string | null;
  period_end?: string | null;
  period_type?: string | null;
  fiscal_convention?: string | null;
}): boolean {
  if (fact.period_type === "instant" || !fact.period_start || !fact.period_end)
    return false;
  if (fact.fiscal_convention?.startsWith("TTM:")) return true;
  const days =
    (Date.parse(fact.period_end) - Date.parse(fact.period_start)) / 86400000 +
    1;
  return (
    days === 365 ||
    days === 366 ||
    (fact.fiscal_convention === "52_53_week" && (days === 364 || days === 371))
  );
}
