/// <reference types="node" />
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { describe, expect, it } from "vitest";

const template = readFileSync(new URL("../../infra/templates/console.yaml", import.meta.url), "utf8");
const code = template.match(/      FunctionCode: \|\n((?:        [^\n]*\n)+)/)?.[1]
  .split("\n").map(line => line.slice(8)).join("\n");
if (!code) throw new Error("The deployed CloudFront routing function is missing.");
const handler = runInNewContext(`${code}\nhandler`, {}, { timeout: 1000 });
const shell = readFileSync(new URL("./EnterpriseShell.tsx", import.meta.url), "utf8");
const routes = [...shell.matchAll(/<Route path="([^"]+)"/g)].map(match => match[1]).filter(path => path !== "*");

describe("deployed Console bookmark routing", () => {
  it("serves every declared workspace route and retains query strings and headers", () => {
    expect(routes).toContain("/fleet");
    for (const path of [...routes, "/authenticate/"]) {
      for (const uri of path === "/" || path.endsWith("/") ? [path] : [path, path + "/"]) {
        const request = { uri, method: "GET", querystring: { review: { value: "review:fixture" } }, headers: { accept: { value: "text/html" } } };
        const result = handler({ request });
        expect(result.uri, uri).toBe("/index.html");
        expect(result.querystring).toEqual({ review: { value: "review:fixture" } });
        expect(result.headers).toEqual({ accept: { value: "text/html" } });
      }
    }
  });
  it("serves any extensionless path, including routes the template never listed", () => {
    for (const uri of ["/controller/universal", "/build/onboard/", "/admin/users", "/unrecognized", "/fleet/unknown"]) {
      const request = { uri, method: "GET", querystring: {}, headers: {} };
      expect(handler({ request }).uri, uri).toBe("/index.html");
    }
    // CloudFront Functions run ES5.1: no let/const, arrow functions or template literals.
    expect(code).not.toMatch(/\b(let|const)\s|=>|`/);
  });
  it("preserves API responses, assets and configuration files", () => {
    for (const uri of ["/v1/execute/fleet", "/v1/enterprise/governance", "/v1/missing", "/assets/app.js", "/assets/a.js", "/runtime-config.json", "/favicon.ico"]) {
      const request = { uri, method: "GET", querystring: {}, headers: {} };
      expect(handler({ request }).uri, uri).toBe(uri);
    }
    const apiBehavior = template.match(/        CacheBehaviors:\n([\s\S]*?)\n  ConsoleWebBucketPolicy:/)?.[1];
    // API errors must reach the browser without a static error-page fallback.
    expect(template).not.toContain("CustomErrorResponses:");
    expect(apiBehavior).toContain('PathPattern: "v1/*"');
    expect(apiBehavior).not.toContain("FunctionAssociations:");
  });
});
