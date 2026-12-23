import { describe, test, expect } from "vitest";
import { readFileSync } from "fs";
import { SCHEMA_PATH } from "./show_and_sell_schema";

const TRACKER_CODE_RE =
  /\b(?:(?:API-FIX|SEC|DATA-Q|OWE-Q|CUST|PAY|SSE|UNIT|CYCLE|FIN|CASH|REOPEN|ALLOC|CAL|RPT|INV-Q|SPLIT|AC|PAGE|EVT-Q|OWE|SLOT|SALE-M)-\d[\w-]*|AUTH-(?:U|P(?:-\d+)?))\b/;

const DESCRIPTION_LEAK_PATTERNS: Array<{ label: string; re: RegExp }> = [
  { label: "delivery wave label", re: /\b(?:pre-)?Wave\s*\d/i },
  { label: "stage label", re: /\bStage\s*\d/ },
  { label: "checklist reference", re: /\bchecklist\b/i },
  { label: "section reference", re: /§/ },
  { label: "data model cross-reference", re: /\bdata model\b/i },
  { label: "data query cross-reference", re: /\bdata query\b/i },
  { label: "API contract cross-reference", re: /\bAPI contract\b/i },
  { label: "tracker or test code", re: TRACKER_CODE_RE },
];

export function descriptionLeaks(source: string): string[] {
  const leaks: string[] = [];
  const re = /"""([\s\S]*?)"""/g;
  for (const match of source.matchAll(re)) {
    const body = match[1];
    const line = source.slice(0, match.index).split("\n").length;
    for (const { label, re: pattern } of DESCRIPTION_LEAK_PATTERNS) {
      if (pattern.test(body)) {
        leaks.push(`L${line} description has ${label}: ${body.slice(0, 80)}`);
      }
    }
  }
  return leaks;
}

export function nonMarkerCommentLines(source: string): string[] {
  const offenders: string[] = [];
  let inDescription = false;
  const lines = source.split("\n");

  lines.forEach((rawLine, index) => {
    if (inDescription) {
      if (rawLine.includes('"""')) {
        inDescription = false;
      }
      return;
    }

    let inString = false;
    for (let i = 0; i < rawLine.length; i++) {
      if (rawLine.startsWith('"""', i)) {
        const close = rawLine.indexOf('"""', i + 3);
        if (close !== -1) {
          i = close + 2;
          continue;
        }
        inDescription = true;
        break;
      }
      const ch = rawLine[i];
      if (ch === '"') {
        inString = !inString;
      }
      if (ch === "#" && !inString) {
        const comment = rawLine.slice(i).trim();
        if (comment !== "# participant-safe") {
          offenders.push(`L${index + 1}: ${comment}`);
        }
        break;
      }
    }
  });

  return offenders;
}

export function detachedParticipantMarkers(source: string): string[] {
  const lines = source.split("\n");
  const detached: string[] = [];
  lines.forEach((line, index) => {
    if (line.trim() === "# participant-safe") {
      const next = lines[index + 1]?.trim() ?? "";
      if (!next.startsWith('"""') && !next.startsWith("type ")) {
        detached.push(`L${index + 1}`);
      }
    }
  });
  return detached;
}

const RAW_SCHEMA = readFileSync(SCHEMA_PATH, "utf8");

describe("public GraphQL SDL hygiene", () => {
  test("descriptions expose no delivery-wave, stage, checklist, or tracker/test labels", () => {
    expect(descriptionLeaks(RAW_SCHEMA)).toEqual([]);
  });

  test("# comments are bare # participant-safe markers directly above their type or description", () => {
    expect(nonMarkerCommentLines(RAW_SCHEMA)).toEqual([]);
    expect(detachedParticipantMarkers(RAW_SCHEMA)).toEqual([]);
    const markers = RAW_SCHEMA.split("\n").filter((l) => l.trim() === "# participant-safe");
    expect(markers).toHaveLength(5);
  });

  test("detectors flag internal labels and # prose on an unfixed or regressed schema", () => {
    const bad = [
      "# Show & Sell — Stage 1 (delivery checklist §3.1)",
      "# participant-safe: extra prose about the guard suite",
      '"""Serialization version. Rows written before Wave 3 carry no value (§5.19)."""',
      'type Order {',
      '  """Origin scope (API-FIX-05) with checklist §3.2.1 and (DATA-Q-01, OWE-Q-01, AUTH-U)."""',
      "  unitId: ID! # Bare ID",
      "}",
      "# participant-safe",
      "",
      "type Detached { id: ID! }",
    ].join("\n");

    const leaks = descriptionLeaks(bad);
    expect(leaks.some((l) => l.startsWith("L3 ") && l.includes("delivery wave label"))).toBe(true);
    expect(leaks.some((l) => l.startsWith("L5 ") && l.includes("tracker or test code"))).toBe(true);
    expect(leaks.some((l) => l.startsWith("L5 ") && l.includes("checklist reference"))).toBe(true);
    expect(descriptionLeaks('"""Unit Admin only (AUTH-U)."""')).toHaveLength(1);
    expect(nonMarkerCommentLines(bad)).toEqual([
      "L1: # Show & Sell — Stage 1 (delivery checklist §3.1)",
      "L2: # participant-safe: extra prose about the guard suite",
      "L6: # Bare ID",
    ]);
    expect(detachedParticipantMarkers(bad)).toEqual(["L8"]);
  });
});
