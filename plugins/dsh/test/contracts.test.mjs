// SPDX-License-Identifier: MIT

import assert from "node:assert/strict";
import test from "node:test";
import {
  selectReviewer,
  validateMark,
  validateRegistry,
  validateResult,
} from "../contracts.js";

function validMark() {
  return {
    schema_version: 1,
    run_id: "run-1",
    session_id: "sess-1",
    files: ["/workspace/src/a.py", "/workspace/src/b.ts"],
    repositories: ["/workspace"],
  };
}

test("validates mark identity and absolute unique files", () => {
  const mark = validMark();
  assert.equal(validateMark(mark, "run-1", "sess-1"), mark);
  assert.throws(() => validateMark({ ...mark, files: ["src/a.py"] }), /absolute/);
  assert.throws(
    () => validateMark({ ...mark, files: ["/workspace/a.py", "/workspace/a.py"] }),
    /duplicate/,
  );
});

test("validates result status and expected identity", () => {
  const result = {
    schema_version: 1,
    run_id: "run-1",
    reviewer: "alpha",
    status: "success",
    summary: "No findings",
    findings: [],
  };
  assert.equal(validateResult(result, "run-1", "alpha"), result);
  assert.throws(() => validateResult(result, "run-2", "alpha"), /run_id/);
  assert.throws(() => validateResult(result, "run-1", "beta"), /reviewer/);
  assert.throws(() => validateResult({ ...result, status: "unknown" }), /status/);
  assert.throws(() => validateResult({ ...result, status: "failed" }), /error/);
  const failed = { ...result, status: "failed", error: { message: "exit 1" } };
  assert.equal(validateResult(failed), failed);
});

test("selects explicit, default, and sole reviewers deterministically", () => {
  const registry = {
    default_reviewer: "alpha",
    reviewers: {
      alpha: { zcode_agent: "alpha-agent", dsh_tool: "alpha_tool" },
      beta: { zcode_agent: "beta-agent", dsh_tool: "beta_tool" },
    },
  };
  assert.equal(validateRegistry(registry), registry);
  assert.equal(selectReviewer(registry), "alpha");
  assert.equal(selectReviewer(registry, "beta"), "beta");
  assert.equal(selectReviewer({ reviewers: { alpha: registry.reviewers.alpha } }), "alpha");
  assert.throws(() => selectReviewer(registry, "missing"), /unknown reviewer/);
});

test("rejects invalid registry defaults", () => {
  assert.throws(
    () =>
      validateRegistry({
        default_reviewer: "missing",
        reviewers: { alpha: { zcode_agent: "alpha-agent", dsh_tool: "alpha_tool" } },
      }),
    /default_reviewer/,
  );
  assert.throws(
    () =>
      validateRegistry({
        reviewers: {
          alpha: { zcode_agent: "alpha-agent", dsh_tool: "alpha_tool" },
          beta: { zcode_agent: "beta-agent", dsh_tool: "beta_tool" },
        },
      }),
    /default_reviewer/,
  );
});
