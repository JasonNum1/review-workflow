// SPDX-License-Identifier: MIT

import { isAbsolute } from "node:path";

const SCHEMA_VERSION = 1;
const SEVERITIES = new Set(["critical", "high", "medium", "low"]);
const STATUSES = new Set(["success", "failed"]);

function mapping(value, name) {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error(`${name} must be an object`);
  }
  return value;
}

function nonempty(value, name) {
  if (typeof value !== "string" || !value.trim()) {
    throw new Error(`${name} must be a non-empty string`);
  }
  return value;
}

function absolutePaths(value, name) {
  if (!Array.isArray(value)) throw new Error(`${name} must be an array`);
  const seen = new Set();
  for (const item of value) {
    if (typeof item !== "string" || !isAbsolute(item)) {
      throw new Error(`${name} entries must be absolute paths`);
    }
    if (seen.has(item)) throw new Error(`${name} contains duplicate path: ${item}`);
    seen.add(item);
  }
  return value;
}

function identity(value, expected, name) {
  if (expected != null && value !== expected) {
    throw new Error(`${name} mismatch: expected ${expected}, got ${value}`);
  }
}

export function validateMark(data, expectedRunId, expectedSessionId) {
  const mark = mapping(data, "mark");
  if (mark.schema_version !== SCHEMA_VERSION) throw new Error("schema_version must be 1");
  const runId = nonempty(mark.run_id, "run_id");
  const sessionId = nonempty(mark.session_id, "session_id");
  identity(runId, expectedRunId, "run_id");
  identity(sessionId, expectedSessionId, "session_id");
  absolutePaths(mark.files, "files");
  absolutePaths(mark.repositories, "repositories");
  return data;
}

function validateFinding(finding) {
  mapping(finding, "finding");
  if (!SEVERITIES.has(finding.severity)) throw new Error("finding severity is invalid");
  nonempty(finding.path, "finding path");
  if (!Number.isInteger(finding.line) || finding.line < 1) {
    throw new Error("finding line must be a positive integer");
  }
  nonempty(finding.message, "finding message");
  nonempty(finding.suggestion, "finding suggestion");
}

export function validateResult(data, expectedRunId, expectedReviewer) {
  const result = mapping(data, "result");
  if (result.schema_version !== SCHEMA_VERSION) throw new Error("schema_version must be 1");
  const runId = nonempty(result.run_id, "run_id");
  const reviewer = nonempty(result.reviewer, "reviewer");
  identity(runId, expectedRunId, "run_id");
  identity(reviewer, expectedReviewer, "reviewer");
  if (!STATUSES.has(result.status)) throw new Error("status must be success or failed");
  if (typeof result.summary !== "string") throw new Error("summary must be a string");
  if (!Array.isArray(result.findings)) throw new Error("findings must be an array");
  for (const finding of result.findings) validateFinding(finding);
  if (result.status === "failed") {
    const error = mapping(result.error, "error");
    nonempty(error.message, "error message");
  }
  return data;
}

export function validateRegistry(data) {
  const registry = mapping(data, "registry");
  const reviewers = mapping(registry.reviewers, "reviewers");
  if (!Object.keys(reviewers).length) throw new Error("reviewers must not be empty");
  for (const [name, config] of Object.entries(reviewers)) {
    nonempty(name, "reviewer name");
    mapping(config, `reviewer ${name}`);
    nonempty(config.zcode_agent, `${name} zcode_agent`);
    nonempty(config.dsh_tool, `${name} dsh_tool`);
    if (config.dsh_adapter != null) nonempty(config.dsh_adapter, `${name} dsh_adapter`);
  }
  const defaultReviewer = registry.default_reviewer;
  if (defaultReviewer != null) {
    nonempty(defaultReviewer, "default_reviewer");
    if (!reviewers[defaultReviewer]) {
      throw new Error(`default_reviewer is not registered: ${defaultReviewer}`);
    }
  }
  if (defaultReviewer == null && Object.keys(reviewers).length > 1) {
    throw new Error("default_reviewer is required when multiple reviewers exist");
  }
  return data;
}

export function selectReviewer(registry, explicit) {
  validateRegistry(registry);
  if (explicit) {
    if (!registry.reviewers[explicit]) throw new Error(`unknown reviewer: ${explicit}`);
    return explicit;
  }
  return registry.default_reviewer ?? Object.keys(registry.reviewers)[0];
}
