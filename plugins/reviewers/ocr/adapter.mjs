// SPDX-License-Identifier: MIT

import { execFile } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { pathToFileURL } from "node:url";
import { promisify } from "node:util";
import { validateMark, validateResult } from "../../dsh/contracts.js";

const execFileAsync = promisify(execFile);
const OCR_TIMEOUT_MS = 3_600_000;
const MAX_OUTPUT_BYTES = 16 * 1024 * 1024;

function writeJson(path, value) {
  mkdirSync(dirname(path), { recursive: true });
  const temp = `${path}.${randomUUID()}.tmp`;
  writeFileSync(temp, `${JSON.stringify(value, null, 2)}\n`);
  renameSync(temp, path);
}

function failedResult(request, message) {
  return {
    schema_version: 1,
    run_id: request.run_id,
    reviewer: request.reviewer,
    status: "failed",
    summary: "OCR review failed",
    findings: [],
    error: { message },
  };
}

const SEVERITIES = new Set(["critical", "high", "medium", "low"]);

function normalizeFinding(item) {
  const path = item.path ?? item.file ?? item.filePath;
  const line = item.start_line ?? item.line ?? item.startLine ?? item.lineNumber;
  const message = item.content ?? item.message ?? item.description ?? item.title;
  const suggestion = item.suggestion_code ?? item.suggestion ?? item.recommendation ?? item.fix ?? message;
  const severity = String(item.severity ?? "medium").toLowerCase();
  if (!SEVERITIES.has(severity) || typeof path !== "string" || !Number.isInteger(line) || line < 1 || typeof message !== "string" || typeof suggestion !== "string") {
    throw new Error("OCR output contains an unrecognized finding");
  }
  return { severity, path, line, message, suggestion };
}

function normalizeOutput(raw, request, mark) {
  const data = JSON.parse(raw);
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    throw new Error("OCR output must be a JSON object");
  }
  const summary = typeof data.summary === "string" ? data.summary : `OCR review completed for ${mark.files.length} file(s)`;
  const rawFindings = data.comments ?? data.findings ?? data.issues ?? data.results ?? [];
  if (!Array.isArray(rawFindings)) throw new Error("OCR output findings must be an array");
  return {
    schema_version: 1,
    run_id: request.run_id,
    reviewer: request.reviewer,
    status: "success",
    summary,
    findings: rawFindings.map(normalizeFinding),
  };
}

export async function runOcrReview(request, mark, background = "", options = {}) {
  const env = options.env ?? process.env;
  const run = options.run ?? execFileAsync;
  try {
    validateMark(mark, request.run_id, request.session_id);
  } catch (error) {
    const result = failedResult(request, error.message);
    writeJson(request.result_file, result);
    return result;
  }
  if (mark.files.length === 0 || mark.repositories.length === 0) {
    const result = {
      schema_version: 1,
      run_id: request.run_id,
      reviewer: request.reviewer,
      status: "success",
      summary: "No Git repositories or code files marked",
      findings: [],
    };
    validateResult(result, request.run_id, request.reviewer);
    writeJson(request.result_file, result);
    return result;
  }

  const runDirectory = dirname(request.result_file);
  mkdirSync(runDirectory, { recursive: true });
  const summaries = [];
  const findings = [];
  let rawOutput = "";
  for (const [index, repository] of mark.repositories.entries()) {
    const candidate = join(runDirectory, `raw-ocr-${index}.json`);
    rmSync(candidate, { force: true });
    try {
      await run(
        "ocr",
        ["review", "--audience", "agent", "--format", "json", "--output", candidate, "-b", background],
        { cwd: repository, env, timeout: OCR_TIMEOUT_MS, maxBuffer: MAX_OUTPUT_BYTES },
      );
      const normalized = normalizeOutput(readFileSync(candidate, "utf8"), request, mark);
      summaries.push(normalized.summary);
      findings.push(...normalized.findings);
      if (!rawOutput) rawOutput = candidate;
    } catch (error) {
      const detail = error?.stderr || error?.stdout || error?.message || String(error);
      const result = failedResult(request, `OCR review failed: ${detail}`);
      writeJson(request.result_file, result);
      return result;
    }
  }
  const result = {
    schema_version: 1,
    run_id: request.run_id,
    reviewer: request.reviewer,
    status: "success",
    summary: summaries.join(" | "),
    findings,
    raw_output: rawOutput,
  };
  try {
    validateResult(result, request.run_id, request.reviewer);
  } catch (error) {
    const failed = failedResult(request, `OCR result validation failed: ${error.message}`);
    writeJson(request.result_file, failed);
    return failed;
  }
  writeJson(request.result_file, result);
  return result;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const valueAfter = (flag) => {
    const index = process.argv.indexOf(flag);
    return index >= 0 ? process.argv[index + 1] : "";
  };
  const requestPath = valueAfter("--request");
  const markPath = valueAfter("--mark");
  const background = valueAfter("--background");
  const request = JSON.parse(readFileSync(requestPath, "utf8"));
  const mark = JSON.parse(readFileSync(markPath, "utf8"));
  const result = await runOcrReview(request, mark, background);
  console.log(JSON.stringify(result));
}
