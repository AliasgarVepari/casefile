// A rule definition in plain words. Mirrors describe_measure, describe_test, describe_condition
// and describe_definition in backend/app/detection/language.py, so a proposed rule reads the
// same here as an approved one does in the rules list (where the backend writes the text).
import type { Condition, Measure, RuleDefinition, RuleTest } from "./types";

const OP_WORDS: Record<string, string> = { "<": "<", "<=": "≤", ">": ">", ">=": "≥", "==": "=", "!=": "≠", in: "in" };

const GROUP_WORDS: Record<string, string> = {
  account: "each account",
  device: "the accounts on one device",
  ip: "the accounts on one address",
  instrument: "the accounts using one payment instrument",
  symbol: "everyone trading one symbol",
  all: "all accounts together",
};

// Python's format(value, "g"): six significant digits, trailing zeros dropped.
export function g(value: number): string {
  if (!Number.isFinite(value)) return String(value);
  if (value === 0) return "0";
  const exponent = Number(value.toExponential(5).split("e")[1]);
  if (exponent < -4 || exponent >= 6) {
    const [mantissa = "", power = "0"] = value.toExponential(5).split("e");
    const digits = mantissa.includes(".") ? mantissa.replace(/0+$/, "").replace(/\.$/, "") : mantissa;
    const n = Number(power);
    return `${digits}e${n < 0 ? "-" : "+"}${String(Math.abs(n)).padStart(2, "0")}`;
  }
  return String(Number(value.toPrecision(6)));
}

export function describeTest(test: RuleTest): string {
  const value = test.value;
  let shown: string;
  if (Array.isArray(value)) shown = `[${value.join(", ")}]`;
  else if (typeof value === "boolean") shown = value ? "yes" : "no";
  else if (typeof value === "number") shown = g(value);
  else shown = value;
  return `${test.field} ${OP_WORDS[test.op] ?? test.op} ${shown}`;
}

export function describeMeasure(measure: Measure): string {
  const what = measure.event;
  let text: string;
  if (measure.of === "count") text = `${what} events`;
  else if (measure.of === "sum") text = `total ${measure.field ?? "?"} of ${what}`;
  else text = `distinct ${measure.field ?? "?"} in ${what}`;
  const where = measure.where ?? [];
  if (where.length > 0) text += " where " + where.map(describeTest).join(" and ");
  return text;
}

export function describeCondition(condition: Condition): string {
  let left = describeMeasure(condition.measure);
  if (condition.per) left = `(${left}) / (${describeMeasure(condition.per)})`;
  return `${left} ${OP_WORDS[condition.op] ?? condition.op} ${g(condition.value)}`;
}

// The whole rule in a few plain lines.
export function describeDefinition(definition: RuleDefinition): string {
  const group = GROUP_WORDS[definition.group_by] ?? definition.group_by;
  const severity = definition.severity ?? "medium";
  const highIf = definition.high_if ?? [];
  const lines = [
    `On each ${definition.on} event, looks at ${group} over the last ${g(definition.window_s)} s. Matches when:`,
    ...definition.conditions.map((c) => `- ${describeCondition(c)}`),
    `Graded ${severity}.`,
  ];
  if (highIf.length > 0) {
    lines[lines.length - 1] = `Graded ${severity}; high when also:`;
    lines.push(...highIf.map((c) => `- ${describeCondition(c)}`));
  }
  return lines.join("\n");
}
