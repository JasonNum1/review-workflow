// SPDX-License-Identifier: MIT
// Copyright 2026 jiwenlong

import { randomUUID } from "node:crypto";
import { tmpdir, homedir } from "node:os";
import { isAbsolute, join, resolve } from "node:path";
import { collectEvent, dispatch, runStop } from "./workflow.js";

const MUTATION_TOOLS = new Set(["write", "edit", "apply_patch", "str_replace_editor"]);

function firstStringField(record, keys) {
  for (const key of keys) {
    if (typeof record[key] === "string" && record[key]) return record[key];
  }
  return "";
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
  const filePath = firstStringField(exec.arguments ?? {}, ["file_path", "path"]);
  if (!filePath) return;
  const cwd = await deps.cwdOf(agent);
  if (!cwd) return;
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
    handleMark(deps, exec, result).catch((error) => {
      ctx.logger.warn(`review-workflow: mark failed: ${error}`);
    });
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
