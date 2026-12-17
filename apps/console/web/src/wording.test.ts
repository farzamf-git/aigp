import { describe, expect, it } from "vitest";

// Plain wording guard (plan WP CON-2, gap 23): the word "harness" never reaches the screen.
// Code names stay allowed: identifiers (HarnessLink), package and module names (aigp-agentic-harness,
// agentic_harness) and lowercase ids, routes and query values ("harness", "view=harnesses").
const sources = import.meta.glob<string>(["./**/*.{ts,tsx,json}", "!./**/*.test.*"], { query: "?raw", import: "default", eager: true });
const word = /(?<![\w-])harness(es)?(?![\w-])/i;
const codeLike = /^[a-z0-9_.:/?=&#${}-]+$/;

function visibleHarnessText(source: string): string[] {
  // String literals, template literals and JSX text (after a `>` that does not end `=>` or `->`, or
  // after a `{expression}`, up to the next tag or expression).
  return [...source.matchAll(/"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'|`([^`]*)`|(?<![=-])>([^<>{}]+)<|(?<![=-])>([^<>{}"'`;\n]+)\{|\}([^<>{}"'`;\n]+)<\//g)]
    .map(match => match[1] ?? match[2] ?? match[3] ?? match[4] ?? match[5] ?? match[6])
    .filter(text => word.test(text) && !codeLike.test(text));
}

describe("plain wording", () => {
  it("shows no 'harness' text in any Console screen source", () => {
    const found = Object.entries(sources).flatMap(([file, source]) => visibleHarnessText(source).map(text => `${file}: ${text}`));
    expect(Object.keys(sources).length).toBeGreaterThan(50);
    expect(found).toEqual([]);
  });

  it("catches labels and prose but allows code names", () => {
    expect(visibleHarnessText(`<h3>Inside this harness</h3> label: "Harnesses" aria-label={\`\${title} harness map\`} <b>{label} harness</b> <p>The harness “{id}”</p>`))
      .toEqual(["Inside this harness", "Harnesses", "${title} harness map", " harness", "The harness “"]);
    expect(visibleHarnessText(`<HarnessLink harness="core">Core</HarnessLink> "aigp-agentic-harness" "view=harnesses" "harness" "HarnessProfile" (a => <b>x</b>)`))
      .toEqual([]);
  });
});
