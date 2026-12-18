// SPDX-License-Identifier: MIT

import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { afterEach, beforeEach, test } from "node:test";
import { runOcrReview } from "../adapter.mjs";

let tmp;
let repo;
let request;
let mark;

beforeEach(() => {
  tmp = mkdtempSync(join(tmpdir(), "review-workflow-ocr-"));
  repo = join(tmp, "repo");
  mkdirSync(repo);
  const runDir = join(tmp, "run");
  request = {
    schema_version: 1,
    run_id: "run-1",
    session_id: "sess-1",
    cwd: repo,
    reviewer: "ocr",
    events_file: join(runDir, "events.jsonl"),
    mark_file: join(runDir, "mark.json"),
    result_file: join(runDir, "result.json"),
  };
  mark = {
    schema_version: 1,
    run_id: "run-1",
    session_id: "sess-1",
    files: [join(repo, "src/a.py")],
    repositories: [repo],
  };
});

afterEach(() => {
  rmSync(tmp, { recursive: true, force: true });
});

function fakeOcr(rawOutput, options = {}) {
  const bin = join(tmp, "bin");
  mkdirSync(bin, { recursive: true });
  const outputLine = options.omitOutput
    ? ""
    : typeof rawOutput === "string"
      ? `fs.writeFileSync(output, ${JSON.stringify(rawOutput)});`
      : `fs.writeFileSync(output, JSON.stringify(${JSON.stringify(rawOutput)}));`;
  const script = `#!/usr/bin/env node
const fs = require("node:fs");
const args = process.argv.slice(2);
fs.writeFileSync(process.env.OCR_ARGS_LOG, JSON.stringify(args));
const output = args[args.indexOf("--output") + 1];
${outputLine}
${options.exitCode ? `process.exit(${options.exitCode});` : ""}
`;
  const path = join(bin, "ocr");
  writeFileSync(path, script);
  chmodSync(path, 0o755);
  return bin + (process.platform === "win32" ? ";" : ":") + process.env.PATH;
}

test("adapter invokes ocr review and normalizes its output", async () => {
  const env = {
    ...process.env,
    PATH: fakeOcr({
      summary: "One issue",
      findings: [
        { severity: "high", path: "src/a.py", line: 3, message: "Problem", suggestion: "Fix it" },
      ],
    }),
    OCR_ARGS_LOG: join(tmp, "args.json"),
  };
  const result = await runOcrReview(request, mark, "Business context", { env });
  assert.equal(result.status, "success", JSON.stringify(result));
  assert.equal(result.reviewer, "ocr");
  assert.equal(result.run_id, "run-1");
  assert.equal(result.summary, "One issue");
  assert.deepEqual(result.findings, [
    { severity: "high", path: "src/a.py", line: 3, message: "Problem", suggestion: "Fix it" },
  ]);
  const args = JSON.parse(readFileSync(env.OCR_ARGS_LOG, "utf8"));
  assert.deepEqual(args.slice(0, 4), ["review", "--audience", "agent", "--format"]);
  assert.equal(args[4], "json");
  assert.ok(args.includes("--output"));
  assert.ok(args.includes("-b"));
  assert.ok(args.includes("Business context"));
  assert.equal(JSON.parse(readFileSync(request.result_file, "utf8")).summary, "One issue");
});

test("adapter returns a failed result when ocr is missing", async () => {
  const result = await runOcrReview(request, mark, "Context", {
    env: { ...process.env, PATH: join(tmp, "empty-bin") },
  });
  assert.equal(result.status, "failed");
  assert.match(result.error.message, /ocr|spawn|ENOENT/i);
});

test("adapter returns a failed result for unreadable raw output", async () => {
  const env = { ...process.env, PATH: fakeOcr("not-json"), OCR_ARGS_LOG: join(tmp, "args.json") };
  const result = await runOcrReview(request, mark, "Context", { env });
  assert.equal(result.status, "failed");
  assert.match(result.error.message, /JSON|output/i);
});

test("adapter maps real OCR comments and start_line/content/suggestion_code fields", async () => {
  const env = {
    ...process.env,
    PATH: fakeOcr({
      comments: [
        {
          severity: "medium",
          path: "src/a.py",
          start_line: 7,
          end_line: 8,
          content: "Real OCR content",
          suggestion_code: "return value",
        },
      ],
    }),
    OCR_ARGS_LOG: join(tmp, "args.json"),
  };
  const result = await runOcrReview(request, mark, "Context", { env });
  assert.equal(result.status, "success", JSON.stringify(result));
  assert.deepEqual(result.findings, [
    { severity: "medium", path: "src/a.py", line: 7, message: "Real OCR content", suggestion: "return value" },
  ]);
});

test("adapter handles nonzero exit, missing output, and invalid severity without throwing", async () => {
  const nonzeroEnv = {
    ...process.env,
    PATH: fakeOcr({ summary: "ignored" }, { exitCode: 2 }),
    OCR_ARGS_LOG: join(tmp, "nonzero-args.json"),
  };
  const nonzero = await runOcrReview(request, mark, "Context", { env: nonzeroEnv });
  assert.equal(nonzero.status, "failed");

  const missingEnv = {
    ...process.env,
    PATH: fakeOcr({ summary: "ignored" }, { omitOutput: true }),
    OCR_ARGS_LOG: join(tmp, "missing-args.json"),
  };
  const missing = await runOcrReview(request, mark, "Context", { env: missingEnv });
  assert.equal(missing.status, "failed");

  const invalidSeverityEnv = {
    ...process.env,
    PATH: fakeOcr({
      comments: [{ severity: "urgent", path: "src/a.py", start_line: 1, content: "x", suggestion_code: "y" }],
    }),
    OCR_ARGS_LOG: join(tmp, "severity-args.json"),
  };
  const invalidSeverity = await runOcrReview(request, mark, "Context", { env: invalidSeverityEnv });
  assert.equal(invalidSeverity.status, "failed");
  assert.equal(JSON.parse(readFileSync(request.result_file, "utf8")).status, "failed");
});

test("adapter CLI writes the unified result file", () => {
  const runDir = join(tmp, "run");
  mkdirSync(runDir, { recursive: true });
  writeFileSync(request.mark_file, JSON.stringify(mark));
  writeFileSync(join(runDir, "request.json"), JSON.stringify(request));
  const env = {
    ...process.env,
    PATH: fakeOcr({ summary: "Clean", findings: [] }),
    OCR_ARGS_LOG: join(tmp, "args.json"),
  };
  const child = spawnSync(
    process.execPath,
    [
      join(dirname(new URL(import.meta.url).pathname), "..", "adapter.mjs"),
      "--request",
      join(runDir, "request.json"),
      "--mark",
      request.mark_file,
      "--background",
      "Context",
    ],
    { env, encoding: "utf8" },
  );
  assert.equal(child.status, 0, child.stderr);
  const result = JSON.parse(readFileSync(request.result_file, "utf8"));
  assert.equal(result.status, "success");
  assert.equal(result.summary, "Clean");
});
