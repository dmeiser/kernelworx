import { describe, test, expect } from "vitest";
import { readFileSync, readdirSync } from "fs";
import { join } from "path";
import { fileURLToPath } from "url";

const __dirname = fileURLToPath(new URL(".", import.meta.url));

const JS_RESOLVERS_DIR = join(
  __dirname,
  "..",
  "..",
  "tofu",
  "application",
  "appsync",
  "js-resolvers",
);
const LIB_DIR = join(JS_RESOLVERS_DIR, "lib");

const ALL_RESOLVERS = readdirSync(JS_RESOLVERS_DIR).filter(
  (f) => f.endsWith(".js") && !f.includes(".test."),
);

const ALL_LIB_GUARDED = readdirSync(LIB_DIR).filter(
  (f) => f.endsWith(".js") && f !== "ids.js" && !f.includes(".test."),
);

const PREFIXES = ["ACCOUNT", "PROFILE", "CATALOG", "CAMPAIGN", "ORDER"];

const SHARED_HELPERS = new Set(
  readdirSync(LIB_DIR)
    .filter((f) => f.endsWith(".js"))
    .flatMap((f) => {
      const source = readFileSync(join(LIB_DIR, f), "utf8");
      return [...source.matchAll(/export function (\w+)/g)].map((m) => m[1]);
    }),
);

function blankComments(source: string): string {
  const out = source.split("");
  let i = 0;
  let lastSignificant = "";
  while (i < source.length) {
    const ch = source[i];
    const next = source[i + 1];

    if (ch === "/" && next === "/") {
      while (i < source.length && source[i] !== "\n") {
        out[i] = " ";
        i += 1;
      }
      continue;
    }

    if (ch === "/" && next === "*") {
      const end = source.indexOf("*/", i + 2);
      const stop = end === -1 ? source.length : end + 2;
      for (let j = i; j < stop; j += 1) {
        if (source[j] !== "\n") out[j] = " ";
      }
      i = stop;
      continue;
    }

    if (ch === '"' || ch === "'" || ch === "`") {
      const quote = ch;
      i += 1;
      while (i < source.length) {
        if (source[i] === "\\") {
          i += 2;
          continue;
        }
        if (source[i] === quote) {
          i += 1;
          break;
        }
        i += 1;
      }
      lastSignificant = "literal";
      continue;
    }

    if (ch === "/" && canStartRegex(lastSignificant)) {
      i += 1;
      let inClass = false;
      while (i < source.length) {
        if (source[i] === "\\") {
          i += 2;
          continue;
        }
        if (source[i] === "[") inClass = true;
        else if (source[i] === "]") inClass = false;
        else if (source[i] === "/" && !inClass) {
          i += 1;
          break;
        } else if (source[i] === "\n") break;
        i += 1;
      }
      while (i < source.length && /[a-z]/.test(source[i])) i += 1;
      lastSignificant = "literal";
      continue;
    }

    if (!/\s/.test(ch)) lastSignificant = ch;
    i += 1;
  }
  return out.join("");
}

function canStartRegex(last: string): boolean {
  if (last === "") return true;
  if (/[)\]}\w$'"`]/.test(last)) return false;
  return true;
}

function interpolatesExistingId(raw: string): boolean {
  if (!raw.startsWith("`")) return false;
  return [...raw.matchAll(/\$\{([^}]*)\}/g)].some((m) => !m[1].includes("autoId("));
}

function findPrefixLiterals(source: string): {
  line: number;
  prefix: string;
  text: string;
  inHelperCall: boolean;
  isMinting: boolean;
}[] {
  const code = blankComments(source);
  const found: ReturnType<typeof findPrefixLiterals> = [];

  const literals: { start: number; end: number; raw: string; value: string }[] = [];
  let i = 0;
  while (i < code.length) {
    const ch = code[i];
    if (ch === '"' || ch === "'" || ch === "`") {
      const quote = ch;
      const start = i;
      i += 1;
      let value = "";
      while (i < code.length) {
        if (code[i] === "\\") {
          value += code[i + 1];
          i += 2;
          continue;
        }
        if (code[i] === quote) {
          i += 1;
          break;
        }
        value += code[i];
        i += 1;
      }
      literals.push({ start, end: i, raw: source.slice(start, i), value });
      continue;
    }
    i += 1;
  }

  for (const lit of literals) {
    const match = new RegExp(`^(${PREFIXES.join("|")})#`).exec(lit.value);
    if (!match) continue;

    const lineStart = source.lastIndexOf("\n", lit.start) + 1;
    const lineEnd = source.indexOf("\n", lit.end);
    const text = source
      .slice(lineStart, lineEnd === -1 ? source.length : lineEnd)
      .trim();

    let p = lit.start - 1;
    let depth = 0;
    while (p >= 0) {
      if (code[p] === ")") depth += 1;
      else if (code[p] === "(") {
        if (depth === 0) break;
        depth -= 1;
      } else if (code[p] === ";" || code[p] === "{" || code[p] === "}") {
        p = -1;
        break;
      } else if (code[p] === "?" || code[p] === ":") {
        p = -1;
        break;
      }
      p -= 1;
    }

    let inHelperCall = false;
    if (p >= 0 && code[p] === "(") {
      let q = p - 1;
      while (q >= 0 && /\s/.test(code[q])) q -= 1;
      const nameEnd = q;
      while (q >= 0 && /[\w$]/.test(code[q])) q -= 1;
      if (SHARED_HELPERS.has(code.slice(q + 1, nameEnd + 1))) inHelperCall = true;
    }

    const isMinting = text.includes("autoId(") && !interpolatesExistingId(lit.raw);

    found.push({
      line: source.slice(0, lit.start).split("\n").length,
      prefix: match[1],
      text,
      inHelperCall,
      isMinting,
    });
  }

  return found;
}

describe("ID-prefix normalization has a single owner (#534)", () => {
  for (const name of ALL_RESOLVERS) {
    const source = readFileSync(join(JS_RESOLVERS_DIR, name), "utf8");

    test(`${name} builds every ACCOUNT#/PROFILE# prefix through lib/ids.js`, () => {
      const offenders = findPrefixLiterals(source)
        .filter((f) => !f.inHelperCall && !f.isMinting)
        .map((f) => `line ${f.line}: ${f.text}`);

      expect(
        offenders,
        `${name} still hand-rolls an ID prefix. Route it through ` +
          `normalizeId from lib/ids.js so the normalization rule has one ` +
          `owner:\n  ${offenders.join("\n  ")}`,
      ).toEqual([]);
    });
  }
});

describe("ID-prefix normalization has a single owner in lib/ (#732)", () => {
  for (const name of ALL_LIB_GUARDED) {
    const source = readFileSync(join(LIB_DIR, name), "utf8");

    test(`${name} builds every ACCOUNT#/PROFILE# prefix through lib/ids.js`, () => {
      const offenders = findPrefixLiterals(source)
        .filter((f) => !f.inHelperCall && !f.isMinting)
        .map((f) => `line ${f.line}: ${f.text}`);

      expect(
        offenders,
        `${name} still hand-rolls an ID prefix. Route it through ` +
          `normalizeId from lib/ids.js so the normalization rule has one ` +
          `owner:\n  ${offenders.join("\n  ")}`,
      ).toEqual([]);
    });
  }
});

describe("the guard catches the duplication it exists to prevent", () => {
  const reintroduced = [
    {
      name: "the inline startsWith ternary #534 removed",
      code: [
        "import { util } from '@aws-appsync/utils';",
        "export function request(ctx) {",
        "  const value = ctx.args.profileId;",
        "  return value.startsWith('PROFILE#') ? value : 'PROFILE#' + value;",
        "}",
      ].join("\n"),
    },
    {
      name: "an inline ACCOUNT# concatenation",
      code: "const accountId = 'ACCOUNT#' + ctx.identity.sub;",
    },
    {
      name: "an inline ACCOUNT# template literal",
      code: "const accountId = `ACCOUNT#${ctx.identity.sub}`;",
    },
    {
      name: "an inlined ORDER#<campaign>#<suffix> order key",
      code: "const orderId = `ORDER#${campaignIdWithoutPrefix}#${suffix}`;",
    },
    {
      name: "an ORDER# mint that interpolates an existing campaign id alongside autoId()",
      code:
        "const orderId = `ORDER#${campaignIdWithoutPrefix}#${util.autoId()}`;",
    },
  ];

  for (const { name, code } of reintroduced) {
    test(`flags ${name}`, () => {
      const offenders = findPrefixLiterals(code).filter((f) => !f.inHelperCall);
      expect(offenders.length).toBeGreaterThan(0);
    });
  }

  test("does not flag a prefix passed to normalizeId", () => {
    const code = "const id = normalizeId(value, 'PROFILE#');";
    expect(findPrefixLiterals(code).filter((f) => !f.inHelperCall)).toEqual([]);
  });

  test("does not flag a prefix passed to normalizeIdOrPrefix", () => {
    const code = "const id = normalizeIdOrPrefix(value, 'ACCOUNT#');";
    expect(findPrefixLiterals(code).filter((f) => !f.inHelperCall)).toEqual([]);
  });

  test("treats an ORDER# mint that interpolates an existing campaign id as a normalization site", () => {
    const found = findPrefixLiterals(
      "const orderId = `ORDER#${campaignIdWithoutPrefix}#${util.autoId()}`;",
    );
    expect(found.length).toBe(1);
    expect(found[0].isMinting).toBe(false);
  });

  test("still exempts a fresh id minted by concatenating autoId()", () => {
    const found = findPrefixLiterals("const campaignId = 'CAMPAIGN#' + util.autoId();");
    expect(found.length).toBe(1);
    expect(found[0].isMinting).toBe(true);
  });

  test("does not flag a prefix that only appears in a comment", () => {
    const code = [
      "// ownerAccountId already has 'ACCOUNT#' prefix from the profile",
      "/* the PROFILE# form is documented in lib/ids.js */",
      "export const x = 1;",
    ].join("\n");
    expect(findPrefixLiterals(code).filter((f) => !f.inHelperCall)).toEqual([]);
  });

  test("does not flag an ACCOUNT# prefix used in a name, not a string", () => {
    const code = "const ACCOUNT_COUNT = 3;";
    expect(findPrefixLiterals(code)).toEqual([]);
  });
});
