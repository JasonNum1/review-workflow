// SPDX-License-Identifier: MIT

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, test } from "node:test";
import {
  buildMark,
  isCodeFile,
  isUnderDir,
  mapPool,
  markRequest,
} from "../mark_tool.js";
import { collectEvent } from "../workflow.js";
import { handleMark } from "../index.js";

let tmp;
let workspace;

beforeEach(() => {
  tmp = mkdtempSync(join(tmpdir(), "review-workflow-mark-"));
  workspace = join(tmp, "workspace");
  mkdirSync(workspace);
});

afterEach(() => {
  rmSync(tmp, { recursive: true, force: true });
});

function event(filePath, cwd = workspace) {
  return { event_id: "evt", session_id: "sess-1", cwd, tool: "edit", file_path: filePath };
}

function initRepo(path) {
  mkdirSync(path, { recursive: true });
  execFileSync("git", ["init"], { cwd: path });
  return execFileSync("git", ["-C", path, "rev-parse", "--show-toplevel"], { encoding: "utf8" }).trim();
}

test("buildMark resolves relative paths, dedupes, and collects one git root per repository", async () => {
  const rootA = initRepo(workspace);
  const rootB = initRepo(join(tmp, "repo-b"));
  const mark = await buildMark(
    [
      event("src/a.py"),
      event(join(workspace, "src/a.py")),
      event("src/b.ts"),
      event(join(rootB, "src/c.py"), rootB),
      event("README.md"),
      event("Makefile"),
      event(join(tmp, "outside.ts"), workspace),
    ],
    "run-1",
    "sess-1",
  );
  assert.deepEqual(mark.files, [
    join(rootA, "src/a.py"),
    join(rootA, "src/b.ts"),
    join(rootB, "src/c.py"),
  ]);
  assert.deepEqual(mark.repositories, [rootA, rootB]);
});

test("markRequest writes a valid manifest and handles symlinked cwd", async () => {
  const real = join(tmp, "real-workspace");
  mkdirSync(real);
  const link = join(tmp, "linked-workspace");
  symlinkSync(real, link);
  const runDir = join(tmp, "run");
  mkdirSync(runDir);
  const eventsFile = join(runDir, "events.jsonl");
  writeFileSync(eventsFile, JSON.stringify(event("src/a.py", link)) + "\n");
  const request = {
    schema_version: 1,
    run_id: "run-1",
    session_id: "sess-1",
    cwd: link,
    reviewer: "alpha",
    events_file: eventsFile,
    mark_file: join(runDir, "mark.json"),
    result_file: join(runDir, "result.json"),
  };
  const output = await markRequest(request);
  const mark = JSON.parse(readFileSync(output, "utf8"));
  assert.deepEqual(mark.files, [join(realpathSync(real), "src/a.py")]);
  assert.deepEqual(mark.repositories, []);
});

test("collectEvent records raw events and keeps sessions isolated", () => {
  collectEvent(tmp, { session_id: "sess-1", cwd: workspace, file_path: "src/a.py" });
  collectEvent(tmp, { session_id: "sess-2", cwd: workspace, file_path: "src/b.py" });
  const first = readFileSync(join(tmp, "sess-1", "events.jsonl"), "utf8").trim().split("\n");
  const second = readFileSync(join(tmp, "sess-2", "events.jsonl"), "utf8").trim().split("\n");
  assert.equal(first.length, 1);
  assert.equal(second.length, 1);
  assert.equal(JSON.parse(first[0]).file_path, "src/a.py");
});

test("apply_patch collects every touched path", async () => {
  const exec = {
    name: "apply_patch",
    agent: { id: "sess-1" },
    arguments: {
      input: [
        "*** Begin Patch",
        "*** Add File: src/a.py",
        "*** Update File: src/b.py",
        "*** Move to: src/c.py",
        "*** Delete File: src/d.py",
        "*** End Patch",
      ].join("\n"),
    },
  };
  const result = { isError: false, meta: { diffs: [{ path: "src/meta.py" }] } };
  await handleMark(
    { rootDir: join(tmp, "state"), cwdOf: async () => workspace },
    exec,
    result,
  );
  const events = readFileSync(join(tmp, "state", "sess-1", "events.jsonl"), "utf8")
    .trim()
    .split("\n")
    .map((line) => JSON.parse(line).file_path);
  assert.deepEqual(events, ["src/meta.py", "src/a.py", "src/b.py", "src/c.py", "src/d.py"]);
});

test("path helpers and bounded mapPool preserve behavior", async () => {
  assert.equal(isCodeFile("a/main.go"), true);
  assert.equal(isCodeFile("README.md"), false);
  assert.equal(isCodeFile("Makefile"), false);
  const real = join(tmp, "real");
  mkdirSync(real);
  const link = join(tmp, "link");
  symlinkSync(real, link);
  assert.equal(isUnderDir(join(link, "a.ts"), real), true);
  assert.equal(isUnderDir(join(tmp, "outside.ts"), real), false);

  let active = 0;
  let peak = 0;
  const result = await mapPool([1, 2, 3, 4, 5, 6], 2, async (value) => {
    active += 1;
    peak = Math.max(peak, active);
    await new Promise((resolve) => setTimeout(resolve, 2));
    active -= 1;
    return value * 2;
  });
  assert.deepEqual(result, [2, 4, 6, 8, 10, 12]);
  assert.equal(peak, 2);
});
