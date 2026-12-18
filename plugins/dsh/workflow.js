// SPDX-License-Identifier: MIT

import { createHash, randomUUID } from "node:crypto";
import { appendFileSync, existsSync, mkdirSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { selectReviewer, validateRegistry, validateResult } from "./contracts.js";

const SCHEMA_VERSION = 1;
const SESSION_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
const MARK_TOOL_PATH = fileURLToPath(new URL("./mark_tool.js", import.meta.url));

function validSession(value) {
  return typeof value === "string" && SESSION_PATTERN.test(value) ? value : "";
}

function sessionDir(rootDir, sessionId) {
  return join(rootDir, sessionId);
}

function statePath(rootDir, sessionId) {
  return join(sessionDir(rootDir, sessionId), "state.json");
}

function activeEventsPath(rootDir, sessionId) {
  return join(sessionDir(rootDir, sessionId), "events.jsonl");
}

function runDir(rootDir, sessionId, runId) {
  return join(sessionDir(rootDir, sessionId), "runs", runId);
}

function readJson(path, fallback = null) {
  try {
    return JSON.parse(readFileSync(path, "utf8"));
  } catch {
    return fallback;
  }
}

function writeJson(path, value) {
  mkdirSync(dirname(path), { recursive: true });
  const temp = `${path}.${randomUUID()}.tmp`;
  writeFileSync(temp, `${JSON.stringify(value, null, 2)}\n`);
  renameSync(temp, path);
}

export function readState(rootDir, sessionId) {
  const state = readJson(statePath(rootDir, sessionId), {});
  return state && typeof state.status === "string" ? state : { status: "idle" };
}

function activeSize(rootDir, sessionId) {
  try {
    return statSync(activeEventsPath(rootDir, sessionId)).size;
  } catch {
    return 0;
  }
}

function configHash(path) {
  try {
    return createHash("sha256").update(readFileSync(path)).digest("hex");
  } catch {
    return createHash("sha256").update("").digest("hex");
  }
}

export function collectEvent(rootDir, payload) {
  const sessionId = validSession(payload?.session_id);
  const cwd = payload?.cwd;
  const filePath = payload?.file_path;
  if (!sessionId || typeof cwd !== "string" || !cwd || typeof filePath !== "string" || !filePath) return;
  mkdirSync(sessionDir(rootDir, sessionId), { recursive: true });
  const event = {
    event_id: randomUUID(),
    session_id: sessionId,
    cwd,
    tool: payload.tool ?? "",
    file_path: filePath,
  };
  appendFileSync(activeEventsPath(rootDir, sessionId), `${JSON.stringify(event)}\n`);
}

function readRegistry(path) {
  const registry = readJson(path);
  if (!registry) throw new Error(`reviewer registry not found or invalid: ${path}`);
  return validateRegistry(registry);
}

function coordinatorInstruction(request, reviewerConfig) {
  const requestPath = join(dirname(request.mark_file), "request.json");
  const reviewerInstruction = reviewerConfig.dsh_adapter
    ? `Run node "${reviewerConfig.dsh_adapter}" --request "${requestPath}" --mark "${request.mark_file}" --background "<business context>" via the configured \`${reviewerConfig.dsh_tool}\` reviewer.`
    : `Use the configured \`${reviewerConfig.dsh_tool}\` reviewer tool with ${requestPath}, ${request.mark_file}, and required output path ${request.result_file}.`;
  return (
    "A review-workflow run is ready. Perform these steps in order; do not review the changes yourself. " +
    `1. Run node "${MARK_TOOL_PATH}" --request "${requestPath}" (or use the \`mark_agent\` tool with only that request path). ` +
    `2. Read ${request['mark_file']}; if marking fails, stop and report the raw error. ` +
    "If mark.files or mark.repositories is empty, report that no reviewable code changes were marked and stop without dispatching the reviewer. " +
    `3. Otherwise, ${reviewerInstruction} Include short business context when available. ` +
    "The reviewer must produce the unified result file without modifying project files. " +
    "If the reviewer fails to start, write a failed result with the same run_id and reviewer and a structured error, then report the raw error. " +
    "4. Present the returned status, summary, and findings. Do not apply fixes or commit automatically. " +
    "The next turn end validates run_id and reviewer before releasing."
  );
}

export function dispatch(deps, data, explicit) {
  const sessionId = validSession(data?.session_id);
  const cwd = data?.cwd || "";
  if (!sessionId) return null;
  const state = readState(deps.rootDir, sessionId);
  if (state.status === "awaiting_result") return null;
  const size = activeSize(deps.rootDir, sessionId);
  const fingerprint = configHash(deps.registryPath);
  if (!explicit && state.status === "notice" && state.events_size === size && state.config_hash === fingerprint) {
    return null;
  }

  let registry;
  try {
    registry = readRegistry(deps.registryPath);
  } catch (error) {
    if (explicit) throw error;
    writeJson(statePath(deps.rootDir, sessionId), { status: "notice", events_size: size, config_hash: fingerprint });
    return { text: `review-workflow could not select a reviewer: ${error.message}` };
  }
  let reviewer;
  try {
    reviewer = selectReviewer(registry, explicit);
  } catch (error) {
    if (explicit) throw error;
    writeJson(statePath(deps.rootDir, sessionId), { status: "notice", events_size: size, config_hash: fingerprint });
    return { text: `review-workflow could not select a reviewer: ${error.message}` };
  }
  if (size === 0) return null;

  const runId = randomUUID();
  const currentRun = runDir(deps.rootDir, sessionId, runId);
  mkdirSync(currentRun, { recursive: true });
  const batchEvents = join(currentRun, "events.jsonl");
  renameSync(activeEventsPath(deps.rootDir, sessionId), batchEvents);
  const request = {
    schema_version: SCHEMA_VERSION,
    run_id: runId,
    session_id: sessionId,
    cwd,
    reviewer,
    events_file: batchEvents,
    mark_file: join(currentRun, "mark.json"),
    result_file: join(currentRun, "result.json"),
  };
  writeJson(join(currentRun, "request.json"), request);
  writeJson(statePath(deps.rootDir, sessionId), { status: "awaiting_result", run_id: runId, reviewer });
  return { text: coordinatorInstruction(request, registry.reviewers[reviewer]), request };
}

function writeFailureResult(request, message) {
  writeJson(request.result_file, {
    schema_version: SCHEMA_VERSION,
    run_id: request.run_id,
    reviewer: request.reviewer,
    status: "failed",
    summary: "Review workflow failed",
    findings: [],
    error: { message },
  });
}

export function failRun(request, message) {
  writeFailureResult(request, message || "unknown reviewer failure");
}

export function complete(deps, data) {
  const sessionId = validSession(data?.session_id);
  if (!sessionId) return null;
  const state = readState(deps.rootDir, sessionId);
  if (state.status !== "awaiting_result") return null;
  const currentRun = runDir(deps.rootDir, sessionId, state.run_id);
  const fallback = {
    run_id: state.run_id,
    reviewer: state.reviewer,
    result_file: join(currentRun, "result.json"),
  };
  const request = readJson(join(currentRun, "request.json"));
  const validRequest = request
    && request.run_id === state.run_id
    && request.reviewer === state.reviewer
    && typeof request.result_file === "string"
    && request.result_file.length > 0;
  const effectiveRequest = validRequest ? request : fallback;
  let error = validRequest ? null : "request is missing or invalid";
  const result = validRequest ? readJson(effectiveRequest.result_file) : null;
  if (validRequest && !result) {
    error = "result is missing or not valid JSON";
  } else if (validRequest) {
    try {
      validateResult(result, state.run_id, state.reviewer);
    } catch (validationError) {
      error = validationError.message;
    }
  }
  if (error) {
    writeFailureResult(effectiveRequest, error);
    writeJson(statePath(deps.rootDir, sessionId), { status: "idle", last_run_id: state.run_id, last_status: "failed" });
    return { text: `review-workflow could not accept the reviewer result: ${error}. Report this failure and do not retry automatically.` };
  }
  writeJson(statePath(deps.rootDir, sessionId), {
    status: "idle",
    last_run_id: state.run_id,
    last_status: result.status,
  });
  return null;
}

export function runStop(deps, data) {
  const sessionId = validSession(data?.session_id);
  if (!sessionId) return null;
  return readState(deps.rootDir, sessionId).status === "awaiting_result"
    ? complete(deps, data)
    : dispatch(deps, data);
}

export function requestExists(deps, sessionId) {
  return existsSync(statePath(deps.rootDir, sessionId));
}
