import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  adoptionExample, CANONICAL_CAPABILITY_COUNT, CATALOG_AUTHORITY, filterHarnesses,
  HARNESS_DOMAINS, harnessHref, platformCatalog, PLATFORM_ENTRY_COUNT,
} from "./platformCatalog";

const root = fileURLToPath(new URL("../../../../", import.meta.url));
const generator = "apps/console/web/scripts/generate-platform-catalog.py";

describe("source-grounded capability catalog", () => {
  it("is reproducible from the authoritative capability catalog and certification manifests", () => {
    expect(execFileSync("python3", [generator, "--check"], { cwd: root, encoding: "utf8" }))
      .toContain("27 capabilities + Core + Testing");
    const source = readFileSync(`${root}/${CATALOG_AUTHORITY.path}`);
    expect(createHash("sha256").update(source).digest("hex")).toBe(CATALOG_AUTHORITY.sha256);
  });

  it("fails the generation guard when a canonical capability disappears from curated coverage", () => {
    const probe = [
      "import runpy,json",
      `module=runpy.run_path(${JSON.stringify(generator)})`,
      "entries=module['canonical_capabilities'](module['AUTHORITY'].read_text())",
      "content=json.loads(module['CONTENT'].read_text())",
      "del content['rag']",
      "try:",
      "    module['validate_coverage'](entries,content)",
      "except ValueError as error:",
      "    assert 'missing=[\\'rag\\']' in str(error),str(error)",
      "    print('Dropped RAG correctly rejected')",
      "else:",
      "    raise AssertionError('Dropped canonical capability was accepted')",
    ].join("\n");
    expect(execFileSync("python3", ["-c", probe], { cwd: root, encoding: "utf8" }))
      .toContain("Dropped RAG correctly rejected");
  });

  it("keeps 27 canonical capabilities distinct from Core and Testing with all domain memberships", () => {
    expect(CANONICAL_CAPABILITY_COUNT).toBe(27);
    expect(PLATFORM_ENTRY_COUNT).toBe(29);
    expect(new Set(platformCatalog.map(entry => entry.id)).size).toBe(29);
    expect(platformCatalog.filter(entry => entry.domain !== "platform")).toHaveLength(27);
    expect(platformCatalog.filter(entry => entry.domain === "platform").map(entry => entry.name))
      .toEqual(["core", "testing"]);
    expect(Object.fromEntries(HARNESS_DOMAINS.map(domain => [
      domain.id, platformCatalog.filter(entry => entry.domain === domain.id).length,
    ]))).toEqual({ shared: 7, governance: 6, execution: 7, control_plane: 3, delivery: 4, platform: 2 });
  });

  it("preserves the exact distinctions between package, profile and integration dependencies", () => {
    const rag = platformCatalog.find(entry => entry.name === "rag")!;
    expect(rag.package_requires).toEqual(["config", "context", "contracts"]);
    expect(rag.profile_requires).toEqual(["guardrails", "identity", "observability", "policies"]);
    expect(rag.integrates_with).toContain("inference");
    expect(rag.package_requires).not.toContain("inference");
    expect(rag.profile_requires).not.toContain("inference");
    expect(platformCatalog.find(entry => entry.name === "agentcore_runtime")?.import_name)
      .toBe("agentic_harness.execution.runtime.agentcore");
  });

  it("gives every owner concrete boundaries, public API, facets and source references", () => {
    for (const entry of platformCatalog) {
      expect(entry.id).toBe(entry.name);
      expect(entry.owns.length).toBeGreaterThan(0);
      expect(entry.excludes.length).toBeGreaterThan(0);
      expect(entry.inputs.length).toBeGreaterThan(0);
      expect(entry.outputs.length).toBeGreaterThan(0);
      expect(entry.seams.length).toBeGreaterThan(0);
      expect(entry.facets.length).toBeGreaterThanOrEqual(3);
      expect(entry.api.length).toBeGreaterThanOrEqual(3);
      expect(readFileSync(`${root}/${entry.sourcePath}`, "utf8")).toBeTruthy();
      expect(readFileSync(`${root}/${entry.blueprintPath}`, "utf8")).toBeTruthy();
      if (entry.domain !== "platform") {
        expect(entry.certificationPath).toBeTruthy();
        expect(entry.declaredProbes.length).toBeGreaterThan(0);
      }
    }
  });

  it("searches actual functions and detailed facets while respecting domain selection", () => {
    expect(filterHarnesses("RAGToolRequest").map(entry => entry.id)).toEqual(["rag"]);
    expect(filterHarnesses("citations", "execution").some(entry => entry.id === "rag")).toBe(true);
    expect(filterHarnesses("on-behalf-of", "shared").map(entry => entry.id)).toEqual(["identity"]);
    expect(filterHarnesses("", "delivery").map(entry => entry.id)).toEqual(["deployment", "iam", "ci", "cd"]);
    expect(filterHarnesses("does-not-exist")).toEqual([]);
    expect(filterHarnesses("")).toHaveLength(PLATFORM_ENTRY_COUNT);
  });

  it("keeps unrelated URL state when linking or selecting a capability", () => {
    const destination = harnessHref("rag", "?view=agents&scope=application%3Areference&harnessDomain=execution&trace=journey%3A42");
    const url = new URL(destination, "https://console.example");
    expect(url.pathname).toBe("/releases");
    expect(url.searchParams.get("view")).toBe("harnesses");
    expect(url.searchParams.get("harness")).toBe("rag");
    expect(url.searchParams.get("scope")).toBe("application:reference");
    expect(url.searchParams.get("harnessDomain")).toBe("execution");
    expect(url.searchParams.get("trace")).toBe("journey:42");
  });

  it("keeps adoption examples provider-neutral and separates selection from certification", () => {
    const providerConstructor = "boto" + "3";
    const providerCalls = new RegExp(`\\b(?:${providerConstructor}|client|deploy|invoke|advance)\\s*\\(`);
    for (const entry of platformCatalog) {
      const code = adoptionExample(entry);
      expect(code).not.toMatch(providerCalls);
      expect(code).not.toContain("LIVE_CERTIFIED");
      expect(code).toContain(entry.name === "testing" ? "load_packaged_harness_catalog" : `build_profile("${entry.name}"`);
    }
  });

  it("renders a read-only explorer without borrowing role-restricted API reads or mutation controls", async () => {
    const source = (await import("./PlatformExplorer?raw")).default;
    expect(source).not.toMatch(/from ["']\.\/api["']/);
    expect(source).not.toMatch(/(?:^|[^\w.])api\./);
    expect(source).not.toMatch(/\b(?:fetch|XMLHttpRequest)\s*\(/);
    expect(source).toContain('ariaLabel="Find a capability"');
    expect(source).toContain('aria-label={`Inspect ${entry.title} ${entry.summary}`}');
    expect(source).toContain('header="Unknown capability"');
    expect(source).toContain('label: "Adoption"');
    expect(source).toContain('label: "Evidence"');
    expect(source).not.toMatch(/<Button[^>]*>\s*(?:Run|Configure|Deploy|Certify)/);
  });
});
