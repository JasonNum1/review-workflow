// SPDX-License-Identifier: MIT

import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, test } from "node:test";
import { apply, createFollowupMessage, handleMark, handleTurnStopping } from "../index.js";
import { markRequest } from "../mark_tool.js";
import {
  collectEvent,
  complete,
  dispatch,
  readState,
  runStop,
} from "../workflow.js";

let tmp;
let workspace;
let rootDir;
let registryPath;

beforeEach(() => {
  tmp = mkdtempSync(join(tmpdir(), "review-workflow-dsh-"));
  workspace = join(tmp, "workspace");
  mkdirSync(workspace, { recursive: true });
  rootDir = join(tmp, "state");
  registryPath = join(tmp, "config.json");
  writeConfig({
    default_reviewer: "alpha",
    reviewers: {
      alpha: { zcode_agent: "alpha-agent", dsh_tool: "alpha_tool" },
      beta: { zcode_agent: "beta-agent", dsh_tool: "beta_tool" },
    },
  });
});

afterEach(() => {
  rmSync(tmp, { recursive: true, force: true });
});

function writeConfig(value) {
  writeFileSync(registryPath, JSON.stringify(value));
}

function deps() {
  return {
    rootDir,
    registryPath,
    cwdOf: async (agent) => agent.session.header.cwd,
    inflight: new Set(),
    logger: { warn: () => {} },
  };
}

function agent(id = "sess-1") {
  return { id, session: { header: { cwd: workspace } }, followups: [] };
}

function collect(filePath = "src/a.py", sessionId = "sess-1") {
  collectEvent(rootDir, { session_id: sessionId, cwd: workspace, file_path: filePath, tool: "edit" });
}

function fakeAgentResult(request, overrides = {}) {
  const result = {
    schema_version: 1,
    run_id: request.run_id,
    reviewer: request.reviewer,
    status: "success",
    summary: "fake review",
    findings: [],
    ...overrides,
  };
  writeFileSync(request.result_file, JSON.stringify(result));
}

test("default dispatch runs mark then fake reviewer and completes once", async () => {
  collect("src/a.py");
  collect("src/b.ts");
  const output = dispatch(deps(), { session_id: "sess-1", cwd: workspace });
  assert.equal(output.request.reviewer, "alpha");
  assert.match(output.text, /mark_agent/);
  assert.match(output.text, /alpha_tool/);
  assert.match(output.text, /mark_tool\.js/);
  assert.match(output.text, /mark\.files/);
  assert.match(output.text, /mark\.repositories/);
  const mark = JSON.parse(readFileSync(await markRequest(output.request), "utf8"));
  assert.equal(mark.files.length, 2);
  fakeAgentResult(output.request);
  assert.equal(complete(deps(), { session_id: "sess-1" }), null);
  assert.equal(readState(rootDir, "sess-1").status, "idle");
  assert.equal(runStop(deps(), { session_id: "sess-1" }), null);
});

test("explicit and sole reviewer routing select configured host tool", () => {
  collect("src/a.py", "explicit");
  const explicit = dispatch(deps(), { session_id: "explicit", cwd: workspace }, "beta");
  assert.equal(explicit.request.reviewer, "beta");
  assert.match(explicit.text, /beta_tool/);

  writeConfig({ reviewers: { only: { zcode_agent: "only-agent", dsh_tool: "only_tool" } } });
  collect("src/a.py", "sole");
  const sole = dispatch(deps(), { session_id: "sole", cwd: workspace });
  assert.equal(sole.request.reviewer, "only");
  assert.match(sole.text, /only_tool/);
});

test("ambiguous and unknown reviewer fail without repeated dispatch", () => {
  writeConfig({
    reviewers: {
      alpha: { zcode_agent: "alpha-agent", dsh_tool: "alpha_tool" },
      beta: { zcode_agent: "beta-agent", dsh_tool: "beta_tool" },
    },
  });
  collect();
  const ambiguous = dispatch(deps(), { session_id: "sess-1", cwd: workspace });
  assert.match(ambiguous.text, /default_reviewer/);
  assert.notEqual(readState(rootDir, "sess-1").status, "awaiting_result");
  assert.equal(runStop(deps(), { session_id: "sess-1" }), null);

  writeConfig({
    default_reviewer: "alpha",
    reviewers: {
      alpha: { zcode_agent: "alpha-agent", dsh_tool: "alpha_tool" },
      beta: { zcode_agent: "beta-agent", dsh_tool: "beta_tool" },
    },
  });
  assert.throws(
    () => dispatch(deps(), { session_id: "unknown", cwd: workspace }, "missing"),
    /unknown reviewer/,
  );
});

test("missing and mismatched results fail once and release", () => {
  collect();
  const output = dispatch(deps(), { session_id: "sess-1", cwd: workspace });
  const missing = complete(deps(), { session_id: "sess-1" });
  assert.match(missing.text, /result/);
  assert.equal(readState(rootDir, "sess-1").last_status, "failed");
  assert.equal(runStop(deps(), { session_id: "sess-1" }), null);

  collect("src/next.py");
  const second = dispatch(deps(), { session_id: "sess-1", cwd: workspace });
  fakeAgentResult(second.request, { run_id: "old-run" });
  const mismatched = complete(deps(), { session_id: "sess-1" });
  assert.match(mismatched.text, /run_id/);
  assert.equal(readState(rootDir, "sess-1").last_status, "failed");
});

test("new events during review form an isolated next batch", async () => {
  collect("src/a.py");
  const first = dispatch(deps(), { session_id: "sess-1", cwd: workspace });
  await markRequest(first.request);
  collect("src/new.py");
  fakeAgentResult(first.request);
  assert.equal(complete(deps(), { session_id: "sess-1" }), null);
  const second = runStop(deps(), { session_id: "sess-1" });
  assert.notEqual(second.request.run_id, first.request.run_id);
  const mark = JSON.parse(readFileSync(await markRequest(second.request), "utf8"));
  assert.deepEqual(mark.files, [join(realpathSync(workspace), "src/new.py")]);
});

test("notice recovers on config fix and explicit retry", () => {
  writeConfig({
    reviewers: {
      alpha: { zcode_agent: "alpha-agent", dsh_tool: "alpha_tool" },
      beta: { zcode_agent: "beta-agent", dsh_tool: "beta_tool" },
    },
  });
  collect("src/a.py", "config-fix");
  assert.match(dispatch(deps(), { session_id: "config-fix", cwd: workspace }).text, /default_reviewer/);
  writeConfig({
    default_reviewer: "alpha",
    reviewers: {
      alpha: { zcode_agent: "alpha-agent", dsh_tool: "alpha_tool" },
      beta: { zcode_agent: "beta-agent", dsh_tool: "beta_tool" },
    },
  });
  assert.equal(dispatch(deps(), { session_id: "config-fix", cwd: workspace }).request.reviewer, "alpha");

  writeConfig({
    default_reviewer: "alpha",
    reviewers: {
      alpha: { zcode_agent: "alpha-agent", dsh_tool: "alpha_tool" },
      beta: { zcode_agent: "beta-agent", dsh_tool: "beta_tool" },
    },
  });
  collect("src/a.py", "retry");
  assert.throws(() => dispatch(deps(), { session_id: "retry", cwd: workspace }, "missing"), /unknown reviewer/);
  assert.equal(dispatch(deps(), { session_id: "retry", cwd: workspace }, "beta").request.reviewer, "beta");
});

test("malformed request fails closed to idle", () => {
  collect();
  const output = dispatch(deps(), { session_id: "sess-1", cwd: workspace });
  writeFileSync(join(rootDir, "sess-1", "runs", output.request.run_id, "request.json"), "{broken");
  const completed = complete(deps(), { session_id: "sess-1" });
  assert.match(completed.text, /request|result/);
  assert.equal(readState(rootDir, "sess-1").status, "idle");
});

test("turn-stopping waits for pending mark collection", async () => {
  let releaseCwd;
  const cwdReady = new Promise((resolve) => { releaseCwd = resolve; });
  const currentDeps = deps();
  currentDeps.pendingMarks = new Map();
  currentDeps.cwdOf = async (currentAgent) => currentAgent === markAgent ? cwdReady : workspace;
  const markAgent = { id: "sess-1" };
  const markPromise = handleMark(
    currentDeps,
    { name: "write", arguments: { file_path: "src/a.py" }, agent: markAgent },
    { isError: false },
  );
  currentDeps.pendingMarks.set("sess-1", markPromise);
  const currentAgent = agent();
  currentAgent.followup = (message) => currentAgent.followups.push(message);
  const stopping = handleTurnStopping(currentDeps, currentAgent);
  await Promise.resolve();
  assert.equal(currentAgent.followups.length, 0);
  releaseCwd(workspace);
  await Promise.all([markPromise, stopping]);
  assert.equal(currentAgent.followups.length, 1);
});

test("turn-stopping follow-up and command wiring stay generic", async () => {
  collect();
  const currentAgent = agent();
  currentAgent.followup = (message) => currentAgent.followups.push(message);
  const currentDeps = deps();
  await Promise.all([
    handleTurnStopping(currentDeps, currentAgent),
    handleTurnStopping(currentDeps, currentAgent),
  ]);
  assert.equal(currentAgent.followups.length, 1);
  assert.match(currentAgent.followups[0].content[0].text, /mark_agent/);

  const envelope = createFollowupMessage("hello");
  assert.equal(envelope.role, "user");
  assert.equal(envelope.source.kind, "user");

  const listeners = {};
  const commands = [];
  apply({
    get: () => undefined,
    on: (eventName, handler) => { listeners[eventName] = handler; },
    commands: { register: (definition) => commands.push(definition) },
    logger: { warn: () => {} },
  });
  assert.deepEqual(Object.keys(listeners).sort(), ["agent/turn-stopping", "tools/result"]);
  assert.equal(commands[0].name, "review");
});
