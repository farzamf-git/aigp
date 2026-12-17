// SPDX-License-Identifier: Apache-2.0
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdtempSync, mkdirSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { checkOrWrite, collectLicenses } from "./collect-third-party-licenses.mjs";

const sha256 = content => createHash("sha256").update(content).digest("hex");
const json = (path, value) => writeFileSync(path, `${JSON.stringify(value)}\n`);

function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), "aigp-license-test-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const installed = join(root, "node_modules/demo");
  mkdirSync(installed, { recursive: true });
  mkdirSync(join(root, "third-party"), { recursive: true });
  const lock = {
    lockfileVersion: 3, packages: {
      "": {},
      "node_modules/demo": {
        version: "1.0.0", license: "MIT", resolved: "https://registry.npmjs.org/demo/-/demo-1.0.0.tgz",
        integrity: "sha512-Y29udHJvbGxlZA=="
      },
      "node_modules/uninstalled-development-tool": {
        version: "1.0.0", dev: true, optional: true, license: "MPL-2.0"
      }
    }
  };
  json(join(root, "package-lock.json"), lock);
  json(join(installed, "package.json"), { name: "demo", version: "1.0.0", license: "MIT" });
  writeFileSync(join(installed, "LICENSE"), Buffer.from([0x4d, 0x49, 0x54, 0x0d, 0x0a, 0xff]));
  writeFileSync(join(installed, "NOTICE"), "Controlled upstream attribution\r\n");
  json(join(root, "third-party/assets.json"), { schema_version: "aigp.frontend.asset-notices.v1", assets: [] });
  return { root, installed, lock };
}

function fontAsset(root, installed) {
  const payload = Buffer.from("controlled embedded font");
  const source = `@font-face {src:url('data:font/woff2;base64,${payload.toString("base64")}')}`;
  const notice = Buffer.from("Controlled separately retained font attribution\r\n");
  writeFileSync(join(installed, "index.css"), source);
  writeFileSync(join(root, "third-party/OFL.txt"), notice);
  const asset = {
    name: "Controlled font", declared_license: "OFL-1.1",
    source: { url: "https://example.org/controlled/OFL.txt", revision: "1".repeat(40) },
    notice: { path: "third-party/OFL.txt", sha256: sha256(notice), size_bytes: notice.length },
    distribution: {
      installed_path: "node_modules/demo/index.css", sha256: sha256(source),
      embedded_media_type: "font/woff2",
      embedded_assets: [{ sha256: sha256(payload), size_bytes: payload.length }]
    }
  };
  const inventory = { schema_version: "aigp.frontend.asset-notices.v1", assets: [asset] };
  json(join(root, "third-party/assets.json"), inventory);
  return { inventory, notice };
}

test("exact upstream bytes and attribution survive; development tools are excluded", t => {
  const { root, installed } = fixture(t);
  const { notices, index: encoded } = collectLicenses(root);
  const index = JSON.parse(encoded);
  assert.equal(index.runtime_package_count, 1);
  assert.equal(index.packages[0].documents.length, 2);
  for (const doc of index.packages[0].documents) {
    assert.deepEqual(notices.subarray(doc.offset, doc.offset + doc.size_bytes),
      readFileSync(join(installed, doc.file_name)));
  }
  assert.equal(notices.includes(Buffer.from("uninstalled-development-tool")), false);
});

test("regeneration is explicit and a stale artifact stops the build check", t => {
  const { root } = fixture(t);
  assert.throws(() => checkOrWrite(root, "--check"), /Missing or stale/);
  checkOrWrite(root, "--write");
  checkOrWrite(root, "--check");
  writeFileSync(join(root, "public/third-party-licenses/NOTICES.txt"), "changed");
  assert.throws(() => checkOrWrite(root, "--check"), /Missing or stale/);
});

test("updated upstream text cannot silently retain an older notice artifact", t => {
  const { root, installed } = fixture(t);
  checkOrWrite(root, "--write");
  writeFileSync(join(installed, "NOTICE"), "New upstream attribution");
  assert.throws(() => checkOrWrite(root, "--check"), /Missing or stale/);
});

test("metadata is insufficient when the license file is absent", t => {
  const { root, installed } = fixture(t);
  rmSync(join(installed, "LICENSE"));
  assert.throws(() => collectLicenses(root), /Missing upstream runtime license/);
});

test("a different installed package version fails before collection", t => {
  const { root, installed } = fixture(t);
  json(join(installed, "package.json"), { name: "demo", version: "2.0.0", license: "MIT" });
  assert.throws(() => collectLicenses(root), /differs from the lock/);
});

test("missing runtime package remains a gate even when declared optional", t => {
  const { root, installed, lock } = fixture(t);
  lock.packages["node_modules/demo"].optional = true;
  json(join(root, "package-lock.json"), lock);
  rmSync(installed, { recursive: true });
  assert.throws(() => collectLicenses(root));
});

test("a package symlink cannot import unrelated license files", t => {
  const { root, installed } = fixture(t);
  const foreign = mkdtempSync(join(tmpdir(), "aigp-foreign-license-"));
  t.after(() => rmSync(foreign, { recursive: true, force: true }));
  rmSync(installed, { recursive: true });
  symlinkSync(foreign, installed, "dir");
  assert.throws(() => collectLicenses(root), /escaped node_modules/);
});

test("public provenance cannot carry private registry credentials", t => {
  const { root, lock } = fixture(t);
  const contaminated = new URL(lock.packages["node_modules/demo"].resolved);
  contaminated.username = "controlled";
  lock.packages["node_modules/demo"].resolved = contaminated.href;
  json(join(root, "package-lock.json"), lock);
  assert.throws(() => collectLicenses(root), /without credentials/);
});

test("the actual embedded payload and separately sourced font license are retained", t => {
  const { root, installed } = fixture(t);
  const { notice } = fontAsset(root, installed);
  const { notices, index: encoded } = collectLicenses(root);
  const index = JSON.parse(encoded);
  const document = index.asset_notices[0].document;
  assert.deepEqual(notices.subarray(document.offset, document.offset + document.size_bytes), notice);
});

test("a changed embedded font invalidates the reviewed asset inventory", t => {
  const { root, installed } = fixture(t);
  fontAsset(root, installed);
  writeFileSync(join(installed, "index.css"), "changed");
  assert.throws(() => collectLicenses(root), /Embedded asset source changed/);
});

test("wrong payload hashes and changed font license text fail closed", t => {
  const { root, installed } = fixture(t);
  const { inventory } = fontAsset(root, installed);
  inventory.assets[0].distribution.embedded_assets[0].sha256 = "2".repeat(64);
  json(join(root, "third-party/assets.json"), inventory);
  assert.throws(() => collectLicenses(root), /Embedded asset inventory differs/);
  fontAsset(root, installed);
  writeFileSync(join(root, "third-party/OFL.txt"), "changed");
  assert.throws(() => collectLicenses(root), /Embedded asset license changed/);
});

test("missing asset review and unknown command modes cannot produce a distribution", t => {
  const { root } = fixture(t);
  rmSync(join(root, "third-party/assets.json"));
  assert.throws(() => collectLicenses(root));
  assert.throws(() => checkOrWrite(root, "--renew"), /Select/);
});
