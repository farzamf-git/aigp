// SPDX-License-Identifier: Apache-2.0
import { createHash } from "node:crypto";
import {
  existsSync, mkdirSync, readFileSync, readdirSync, realpathSync, writeFileSync
} from "node:fs";
import { dirname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const noticeDirectory = "third-party-licenses";
const noticeFile = "NOTICES.txt";
const indexFile = "index.json";
const documentName = /^(?:(?:licen[cs]e|notice|copying|copyright)(?:[._-].*)?|third[-_]party[-_]licen[cs]es?(?:[._-].*)?)$/i;
const primaryLicense = /^(?:licen[cs]e|copying)(?:[._-].*)?$/i;
const digest = bytes => createHash("sha256").update(bytes).digest("hex");
const bytes = value => Buffer.from(value, "utf8");
const keysEqual = (value, keys) =>
  value && typeof value === "object" && !Array.isArray(value)
  && Object.keys(value).sort().join("\n") === [...keys].sort().join("\n");

function inside(parent, child) {
  const path = relative(parent, child);
  return path !== "" && path !== ".." && !path.startsWith(`..${sep}`) && !path.startsWith(sep);
}

function publicSourceUrl(value) {
  const url = new URL(value);
  if (url.protocol !== "https:" || url.username || url.password || url.search || url.hash)
    throw new Error("Upstream notice provenance requires a public HTTPS URL without credentials.");
}

function checkedRelativeFile(webRoot, path) {
  if (typeof path !== "string" || path.split("/").some(part => part === ".."))
    throw new Error("Asset notice requires an exact repository-relative path.");
  const file = realpathSync(join(webRoot, path));
  if (!inside(realpathSync(webRoot), file)) throw new Error(`Asset notice escaped the web project: ${path}`);
  return file;
}

export function collectLicenses(webRoot) {
  const lockBytes = readFileSync(join(webRoot, "package-lock.json"));
  const lock = JSON.parse(lockBytes);
  if (lock.lockfileVersion !== 3 || !lock.packages)
    throw new Error("A reviewed npm lockfileVersion 3 package inventory is required.");
  const namespace = realpathSync(join(webRoot, "node_modules"));
  const chunks = [bytes(
    "AIGP frontend third-party notices\n\n" +
    "The following upstream documents are retained byte for byte. Package license\n" +
    "declarations describe upstream metadata; this collection does not relicense\n" +
    "dependencies or establish blanket license compatibility. Development-only\n" +
    "packages are outside this runtime collection. AWS architecture icons retain\n" +
    "their separate provenance and usage conditions; see architecture-icons/README.md.\n"
  )];
  const packages = [];
  let offset = chunks[0].length;
  const entries = Object.entries(lock.packages)
    .filter(([path, entry]) => path && entry.dev !== true)
    .sort(([left], [right]) => left.localeCompare(right, "en"));
  for (const [path, entry] of entries) {
    if (
      !path.startsWith("node_modules/") || path.split("/").some(part => part === "..")
      || entry.link || typeof entry.version !== "string"
      || typeof entry.license !== "string" || !entry.license.trim()
      || typeof entry.resolved !== "string" || typeof entry.integrity !== "string"
    ) throw new Error(`Unidentified locked runtime package: ${path}`);
    publicSourceUrl(entry.resolved);
    const directory = realpathSync(join(webRoot, path));
    if (!inside(namespace, directory)) throw new Error(`Runtime package escaped node_modules: ${path}`);
    const installed = JSON.parse(readFileSync(join(directory, "package.json"), "utf8"));
    const expectedName = path.split("node_modules/").at(-1);
    if (
      installed.name !== expectedName || installed.version !== entry.version
      || installed.license !== entry.license
    ) throw new Error(`Installed runtime identity/license differs from the lock: ${path}`);
    const filenames = readdirSync(directory, { withFileTypes: true })
      .filter(item => item.isFile() && documentName.test(item.name))
      .map(item => item.name).sort((left, right) => left.localeCompare(right, "en"));
    if (!filenames.some(name => primaryLicense.test(name)))
      throw new Error(`Missing upstream runtime license text: ${path}`);
    const documents = [];
    for (const filename of filenames) {
      const content = readFileSync(join(directory, filename));
      if (!content.length) throw new Error(`Empty upstream notice: ${path}/${filename}`);
      const heading = bytes(
        `\n\n===== ${installed.name}@${installed.version} (${path}) / ${filename} =====\n`
      );
      chunks.push(heading, content);
      offset += heading.length;
      documents.push({ file_name: filename, offset, size_bytes: content.length, sha256: digest(content) });
      offset += content.length;
    }
    packages.push({
      install_path: path, name: installed.name, version: installed.version,
      declared_license: entry.license,
      source: { resolved: entry.resolved, integrity: entry.integrity },
      documents
    });
  }
  if (!packages.length) throw new Error("No locked runtime dependencies were found.");
  const assetInventory = JSON.parse(readFileSync(join(webRoot, "third-party", "assets.json"), "utf8"));
  if (
    !keysEqual(assetInventory, ["schema_version", "assets"])
    || assetInventory.schema_version !== "aigp.frontend.asset-notices.v1"
    || !Array.isArray(assetInventory.assets)
  ) throw new Error("A reviewed embedded-asset notice inventory is required.");
  const assetNotices = [];
  for (const asset of assetInventory.assets) {
    if (
      !keysEqual(asset, ["name", "declared_license", "source", "notice", "distribution"])
      || typeof asset.name !== "string" || !asset.name || typeof asset.declared_license !== "string"
      || !keysEqual(asset.source, ["url", "revision"])
      || !keysEqual(asset.notice, ["path", "sha256", "size_bytes"])
      || !keysEqual(asset.distribution, ["installed_path", "sha256", "embedded_media_type", "embedded_assets"])
      || !/^[a-f0-9]{40}$/.test(asset.source.revision)
      || !/^font\/(?:woff2?|ttf|otf)$/.test(asset.distribution.embedded_media_type)
      || !Array.isArray(asset.distribution.embedded_assets)
      || !asset.distribution.embedded_assets.length
      || !packages.some(pkg => asset.distribution.installed_path.startsWith(`${pkg.install_path}/`))
    ) throw new Error("Unidentified embedded asset notice.");
    publicSourceUrl(asset.source.url);
    const source = readFileSync(checkedRelativeFile(webRoot, asset.distribution.installed_path));
    if (digest(source) !== asset.distribution.sha256) throw new Error(`Embedded asset source changed: ${asset.name}`);
    const media = asset.distribution.embedded_media_type;
    const payloads = [...source.toString("utf8").matchAll(new RegExp(`data:${media};base64,([A-Za-z0-9+/=]+)`, "g"))]
      .map(match => {
        const content = Buffer.from(match[1], "base64");
        if (content.toString("base64") !== match[1]) throw new Error("Malformed embedded asset.");
        return { sha256: digest(content), size_bytes: content.length };
      });
    if (JSON.stringify(payloads) !== JSON.stringify(asset.distribution.embedded_assets))
      throw new Error(`Embedded asset inventory differs: ${asset.name}`);
    const content = readFileSync(checkedRelativeFile(webRoot, asset.notice.path));
    if (digest(content) !== asset.notice.sha256 || content.length !== asset.notice.size_bytes)
      throw new Error(`Embedded asset license changed: ${asset.name}`);
    const heading = bytes(`\n\n===== ${asset.name} / ${asset.notice.path} =====\n`);
    chunks.push(heading, content);
    offset += heading.length;
    assetNotices.push({ ...asset, document: { offset, sha256: digest(content), size_bytes: content.length } });
    offset += content.length;
  }
  const notices = Buffer.concat(chunks);
  const index = {
    schema_version: "aigp.frontend-third-party-notices.v1",
    package_lock_sha256: digest(lockBytes),
    runtime_package_count: packages.length,
    artifact: { path: `${noticeDirectory}/${noticeFile}`, sha256: digest(notices), size_bytes: notices.length },
    packages,
    asset_notices: assetNotices
  };
  return { notices, index: bytes(`${JSON.stringify(index, null, 2)}\n`) };
}

export function checkOrWrite(webRoot, mode) {
  if (!["--check", "--write"].includes(mode)) throw new Error("Select --check or explicit --write.");
  const collection = collectLicenses(webRoot);
  const output = join(webRoot, "public", noticeDirectory);
  const files = [[noticeFile, collection.notices], [indexFile, collection.index]];
  if (mode === "--write") {
    mkdirSync(output, { recursive: true });
    for (const [name, content] of files) writeFileSync(join(output, name), content);
  } else {
    for (const [name, content] of files) {
      const target = join(output, name);
      if (!existsSync(target) || !readFileSync(target).equals(content))
        throw new Error(`Missing or stale frontend notices: ${name}; regenerate and review the exact diff.`);
    }
  }
  return JSON.parse(collection.index);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  if (process.argv.length !== 3) throw new Error("Usage: collect-third-party-licenses.mjs --check|--write");
  const webRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
  const index = checkOrWrite(webRoot, process.argv[2]);
  console.log(`Frontend notices: ${index.runtime_package_count} locked runtime packages; ${index.artifact.sha256}`);
}
