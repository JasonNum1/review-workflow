// SPDX-License-Identifier: MIT
// Copyright 2026 jiwenlong

import { randomUUID } from "node:crypto";
import { tmpdir, homedir } from "node:os";
import { join } from "node:path";
import { collectEvent, dispatch, runStop } from "./workflow.js";

const MUTATION_TOOLS = new Set(["write", "edit", "apply_patch", "str_replace_editor"]);
const PATCH_HEADER_PATTERN = /^\*\*\* (?:Add File|Update File|Move to|Delete File):\s*(.+)$/gm;

function firstStringField(record, keys) {
  for (const key of keys) {
    if (typeof record[key] === "string" && record[key]) return record[key];
  }
  return "";
}

function patchPaths(exec, result) {
  const paths = [];
  const append = (value) => {
    if (typeof value === "string" && value.trim()) paths.push(value.trim());
  };
  if (Array.isArray(result?.meta?.diffs)) {
    for (const diff of result.meta.diffs) append(diff?.path ?? diff?.file_path);
  }
  if (Array.isArray(result?.meta?.affectedPaths)) {
    for (const path of result.meta.affectedPaths) append(path);
  }
  const input = exec?.arguments?.input;
  if (typeof input === "string") {
    for (const match of input.matchAll(PATCH_HEADER_PATTERN)) append(match[1]);
  }
  return [...new Set(paths)];
}

export function createFollowupMessage(text) {
  return {
    id: randomUUID(),
    role: "user",
    content: [{ type: "text", text }],
    source: { kind: "user" },
  };
}

export async function handleMark(deps, exec, result) {
  if (!result || result.isError || !exec || !MUTATION_TOOLS.has(exec.name)) return;
  const agent = exec.agent;
  if (!agent?.id) return;
  const cwd = await deps.cwdOf(agent);
  if (!cwd) return;
  if (exec.name === "apply_patch") {
    for (const filePath of patchPaths(exec, result)) {
      collectEvent(deps.rootDir, { session_id: agent.id, cwd, file_path: filePath, tool: exec.name });
    }
    return;
  }
  const filePath = firstStringField(exec.arguments ?? {}, ["file_path", "path"]);
  if (!filePath) return;
  collectEvent(deps.rootDir, {
    session_id: agent.id,
    cwd,
    file_path: filePath,
    tool: exec.name,
  });
}

export async function handleTurnStopping(deps, agent) {
  const sessionId = agent?.id;
  if (!sessionId || deps.inflight.has(sessionId)) return;
  deps.inflight.add(sessionId);
  try {
    const pending = deps.pendingMarks?.get(sessionId);
    if (pending) await pending;
    const cwd = await deps.cwdOf(agent);
    const output = runStop(deps, { session_id: sessionId, cwd });
    if (output?.text) await Promise.resolve(agent.followup(createFollowupMessage(output.text)));
  } finally {
    deps.inflight.delete(sessionId);
  }
}

export const name = "review-workflow";
export const inject = ["commands"];

export function apply(ctx) {
  const deps = {
    rootDir: join(tmpdir(), "review-workflow"),
    registryPath: process.env.REVIEW_WORKFLOW_CONFIG || join(homedir(), ".config", "review-workflow", "config.json"),
    inflight: new Set(),
    pendingMarks: new Map(),
    cwdOf: async (agent) => {
      try {
        const workingDirectory = ctx.get("workingDirectory");
        if (workingDirectory) return await workingDirectory.ensure(agent);
      } catch {
        // Fall back to the session header cwd.
      }
      return agent?.session?.header?.cwd ?? "";
    },
    logger: ctx.logger,
  };

  ctx.on("tools/result", (exec, result) => {
    const sessionId = exec?.agent?.id;
    const task = handleMark(deps, exec, result).catch((error) => {
      ctx.logger.warn(`review-workflow: mark failed: ${error}`);
    });
    if (sessionId) {
      deps.pendingMarks.set(sessionId, task);
      task.finally(() => {
        if (deps.pendingMarks.get(sessionId) === task) deps.pendingMarks.delete(sessionId);
      });
    }
  });

  ctx.on("agent/turn-stopping", async (event) => {
    try {
      await handleTurnStopping(deps, event?.agent);
    } catch (error) {
      ctx.logger.warn(`review-workflow: gate failed: ${error}`);
    }
  });

  try {
    ctx.commands.register({
      name: "review",
      description: "Run one configured review-workflow reviewer on the current session changes.",
      input: { hint: "[reviewer]" },
      handler: async (context) => {
        try {
          const agent = context?.agent;
          const sessionId = agent?.id;
          if (!sessionId) return { kind: "error", text: "No active session." };
          const pending = deps.pendingMarks.get(sessionId);
          if (pending) await pending;
          const cwd = await deps.cwdOf(agent);
          const explicit = String(context?.rawInput ?? "").trim() || undefined;
          const output = dispatch(deps, { session_id: sessionId, cwd }, explicit);
          if (!output) return { kind: "success", text: "No pending change events." };
          await Promise.resolve(agent.followup(createFollowupMessage(output.text)));
          return { kind: "success", text: "Review workflow dispatched." };
        } catch (error) {
          ctx.logger.warn(`review-workflow: /review dispatch failed: ${error}`);
          return { kind: "error", text: `review-workflow dispatch failed: ${error}` };
        }
      },
    });
  } catch (error) {
    ctx.logger.warn(`review-workflow: could not register /review: ${error}`);
  }
}
