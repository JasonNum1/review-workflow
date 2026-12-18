// SPDX-License-Identifier: MIT

import { execFile } from "node:child_process";
import { randomUUID } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, realpathSync, renameSync, writeFileSync } from "node:fs";
import { basename, dirname, extname, isAbsolute, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { promisify } from "node:util";
import { validateMark } from "./contracts.js";

const SCHEMA_VERSION = 1;
const GIT_CHECK_TIMEOUT_MS = 10_000;
const GIT_PROBE_CONCURRENCY = 8;
const execFileAsync = promisify(execFile);

export const CODE_EXTENSIONS = new Set([
  ".java", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
  ".py", ".go", ".rs", ".sql", ".xml", ".yml", ".yaml",
  ".vue", ".html", ".css", ".scss", ".less",
  ".c", ".h", ".cpp", ".hpp", ".cc",
  ".kt", ".php", ".rb", ".swift", ".m", ".mm",
  ".sh", ".bash", ".gradle", ".toml", ".proto",
]);

function canonicalPath(path) {
  const fallback = resolve(path);
  let current = fallback;
  const missing = [];
  while (true) {
    try {
      return join(realpathSync(current), ...missing.reverse());
    } catch {
      const parent = dirname(current);
      if (parent === current) return fallback;
      missing.push(basename(current));
      current = parent;
    }
  }
}

export function isCodeFile(filePath) {
  return CODE_EXTENSIONS.has(extname(filePath).toLowerCase());
}

export function isUnderDir(path, directory) {
  const root = canonicalPath(directory);
  const target = canonicalPath(path);
  return target === root || target.startsWith(root + "/") || target.startsWith(root + "\\");
}

export async function mapPool(items, limit, fn) {
  const requested = Number.isInteger(limit) && limit > 0 ? limit : 1;
  const width = Math.min(requested, items.length);
  const results = new Array(items.length);
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      const index = next++;
      results[index] = await fn(items[index]);
    }
  };
  await Promise.all(Array.from({ length: width }, worker));
  return results;
}

async function gitRootFromExistingAncestor(directory) {
  let current = canonicalPath(directory);
  while (true) {
    if (existsSync(current)) {
      try {
        const { stdout } = await execFileAsync("git", ["-C", current, "rev-parse", "--show-toplevel"], {
          timeout: GIT_CHECK_TIMEOUT_MS,
        });
        return canonicalPath(stdout.trim());
      } catch {
        // Try the parent directory.
      }
    }
    const parent = dirname(current);
    if (parent === current) return "";
    current = parent;
  }
}

export async function buildMark(events, runId, sessionId) {
  const files = [];
  const seen = new Set();
  for (const event of events) {
    if (!event || typeof event.cwd !== "string" || !event.cwd || typeof event.file_path !== "string" || !event.file_path) continue;
    const absolute = isAbsolute(event.file_path) ? event.file_path : resolve(event.cwd, event.file_path);
    if (!isCodeFile(absolute) || !isUnderDir(absolute, event.cwd)) continue;
    const canonical = canonicalPath(absolute);
    if (seen.has(canonical)) continue;
    seen.add(canonical);
    files.push(canonical);
  }
  const directories = [...new Set(files.map((file) => dirname(file)))];
  const roots = await mapPool(directories, GIT_PROBE_CONCURRENCY, gitRootFromExistingAncestor);
  return {
    schema_version: SCHEMA_VERSION,
    run_id: runId,
    session_id: sessionId,
    files,
    repositories: [...new Set(roots.filter(Boolean))],
  };
}

function readEvents(path) {
  try {
    return readFileSync(path, "utf8")
      .split("\n")
      .filter((line) => line.trim())
      .flatMap((line) => {
        try {
          const value = JSON.parse(line);
          return value && typeof value === "object" ? [value] : [];
        } catch {
          return [];
        }
      });
  } catch {
    return [];
  }
}

function writeJson(path, value) {
  mkdirSync(dirname(path), { recursive: true });
  const temp = `${path}.${randomUUID()}.tmp`;
  writeFileSync(temp, `${JSON.stringify(value, null, 2)}\n`);
  renameSync(temp, path);
}

export async function markRequest(request) {
  const mark = await buildMark(readEvents(request.events_file), request.run_id, request.session_id);
  validateMark(mark, request.run_id, request.session_id);
  writeJson(request.mark_file, mark);
  return request.mark_file;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const requestIndex = process.argv.indexOf("--request");
  const requestPath = requestIndex >= 0 ? process.argv[requestIndex + 1] : "";
  const request = JSON.parse(readFileSync(requestPath, "utf8"));
  console.log(await markRequest(request));
}
