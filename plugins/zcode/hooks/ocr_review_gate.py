#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Code review gate hook script (ocr-review-pipeline).

mark: PostToolUse(Edit/Write/ApplyPatch) decides whether an edit counts as
      "session changed code"; if so, writes a dirty marker and records the
      changed file path (<session_id>.files).
stop: On Stop, if a dirty marker exists, locates the owning git repository
      from the recorded changed files (in a multi-repo workspace the session
      cwd is an aggregate root that is not itself a repo, so cwd alone cannot
      decide) and blocks the session once, instructing it to dispatch the
      ocr-reviewer subagent, which reviews the changes with the ocr CLI
      (ocr review first, delegate mode as fallback). When ocr is not on PATH,
      blocks once with install instructions instead. When none of the changes
      fall inside a git repository (or, for legacy markers without recorded
      paths, cwd is not a repo), the session is released permanently.
      The review never runs inside the hook: the hook is only the gate; the
      review belongs to the ocr-reviewer subagent driving the ocr CLI.
Convention: any exception exits silently with code 0 (fail-open) -- a hook
malfunction must never block the session.
"""

import json
import os
import shutil
import subprocess
import sys

# Host-tunable constants live together so adapting the gate to another agent
# host (e.g. DSH) is a single-spot edit.

MARKER_DIR = os.path.join(os.environ.get("TMPDIR", "/tmp"), "ocr-review-pipeline-hook")
MARKER_DIRTY = "dirty"
MARKER_REVIEWED = "reviewed"

OCR_AGENT_NAME = "ocr-reviewer"
OCR_INSTALL_COMMAND = "npm i -g @alibaba-group/open-code-review"

GIT_CHECK_TIMEOUT_SECONDS = 10

# Code-extension whitelist: only matching edits mark the session dirty;
# documentation-like changes (.md/.json/...) never trigger a review.
CODE_EXTENSIONS = {
    ".java", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".py", ".go", ".rs", ".sql", ".xml", ".yml", ".yaml",
    ".vue", ".html", ".css", ".scss", ".less",
    ".c", ".h", ".cpp", ".hpp", ".cc",
    ".kt", ".php", ".rb", ".swift", ".m", ".mm",
    ".sh", ".bash", ".gradle", ".toml", ".proto",
}

FALLBACK_REASON = (
    "Code changes were made in this session and require a code review. "
    "Immediately dispatch the read-only review subagent with the Agent tool: "
    "subagent_type MUST be \"" + OCR_AGENT_NAME + "\" (never general-purpose, and never "
    "review the changes yourself in this session). "
    "Review scope: uncommitted changes are reviewed against HEAD (workspace mode); "
    "if the session already produced commits, use the commit at session start as the "
    "base. Review every repository listed below. "
    "Pass the subagent a short business background of what this change intends to do "
    "(it forwards the background to ocr via --background). "
    "When the report returns: fix critical and high severity findings immediately, "
    "fix medium findings when the fix is safe and well-defined, discard low severity "
    "items, and never commit automatically. "
    "If the " + OCR_AGENT_NAME + " subagent fails to start (provider-not-found etc.): "
    "stop the review immediately, report the raw error plus a one-line diagnosis to "
    "the user, and end the turn waiting for the user to pick a model -- do not switch "
    "to another agent, do not review in-session, do not keep executing. "
    "Repositories involved: "
)

OCR_MISSING_REASON = (
    "The ocr CLI is required for the code review gate but was not found on PATH. "
    "Tell the user to install it with: " + OCR_INSTALL_COMMAND + " "
    "(then configure a model with ocr config provider; without one the reviewer "
    "falls back to ocr delegate mode automatically). "
    "This session is released after this one-time notice; the gate fires again in "
    "new sessions until ocr is installed."
)


def read_hook_input():
    raw = sys.stdin.read()
    return json.loads(raw) if raw.strip() else {}


def get_field(data, snake, camel):
    # ZCode emits camelCase fields while the compatibility layer injects
    # snake_case ones; accept both.
    return data.get(snake) or data.get(camel)


def get_session_id(data):
    return get_field(data, "session_id", "sessionId") or ""


def marker_path(session_id):
    return os.path.join(MARKER_DIR, session_id)


def read_marker(session_id):
    try:
        with open(marker_path(session_id), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def write_marker(session_id, value):
    os.makedirs(MARKER_DIR, exist_ok=True)
    with open(marker_path(session_id), "w", encoding="utf-8") as f:
        f.write(value)


def is_under_dir(path, directory):
    return os.path.commonpath([os.path.realpath(path), os.path.realpath(directory)]) == (
        os.path.realpath(directory)
    )


def files_path(session_id):
    return os.path.join(MARKER_DIR, session_id + ".files")


def read_changed_files(session_id):
    try:
        with open(files_path(session_id), encoding="utf-8") as f:
            return [line.strip() for line in f if line.strip()]
    except OSError:
        return []


def record_changed_file(session_id, file_path):
    # Append with dedup: a session may edit the same file repeatedly, and
    # unbounded path records would bloat the files list.
    path_file = files_path(session_id)
    try:
        if file_path in read_changed_files(session_id):
            return
        with open(path_file, "a", encoding="utf-8") as f:
            f.write(file_path + "\n")
    except OSError:
        pass  # A failed path record must not block mark; stop falls back to cwd.


def git_repo_root(directory):
    """Return the worktree root of the git repo containing directory, else ""."""
    try:
        result = subprocess.run(
            ["git", "-C", directory, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=GIT_CHECK_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def run_mark(data):
    tool_input = data.get("tool_input") or {}
    file_path = tool_input.get("file_path") or ""
    cwd = data.get("cwd") or ""
    session_id = get_session_id(data)
    if not file_path or not cwd or not session_id:
        return

    if not os.path.isabs(file_path):
        file_path = os.path.join(cwd, file_path)

    # Extensionless code files (e.g. Makefile) are outside the whitelist
    # mechanism and treated as non-code.
    ext = os.path.splitext(file_path)[1].lower()
    if ext not in CODE_EXTENSIONS:
        return

    if not is_under_dir(file_path, cwd):
        return

    write_marker(session_id, MARKER_DIRTY)
    record_changed_file(session_id, file_path)


def run_stop(data):
    session_id = get_session_id(data)
    if not session_id:
        return

    if read_marker(session_id) != MARKER_DIRTY:
        return

    # stop_hook_active=true means this session already continued once because
    # of a block (the review or the notice ran); flip the marker and release,
    # otherwise a persistent dirty marker would block forever.
    if get_field(data, "stop_hook_active", "stopHookActive"):
        write_marker(session_id, MARKER_REVIEWED)
        return

    repo_roots = collect_repo_roots(session_id, data)
    if not repo_roots:
        # The review requires git; when no change lands in a repository (or a
        # legacy marker without paths has a non-repo cwd), there is nothing to
        # review -- release this session permanently.
        write_marker(session_id, MARKER_REVIEWED)
        return

    if shutil.which("ocr") is None:
        # One-time install notice through the same block/flip path; the next
        # stop releases the session via the stop_hook_active branch above.
        print(json.dumps({"decision": "block", "reason": OCR_MISSING_REASON}, ensure_ascii=False))
        return

    # The review always goes through the main-session gate path: block this
    # session and let it dispatch the ocr-reviewer subagent (model and
    # reasoning effort inherit the session configuration; no separate API key
    # beyond the ocr CLI's own LLM config, with delegate mode as fallback).
    # The involved repositories ride along in the reason so the diff base
    # lands in the right repository in a multi-repo workspace.
    reason = FALLBACK_REASON + ", ".join(repo_roots)
    print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))


def collect_repo_roots(session_id, data):
    """Locate the git repo root of each file recorded by mark (deduped, order
    preserved); fall back to the cwd when there are no recorded paths (legacy
    dirty-marker compatibility). An empty list means nothing to review."""
    changed_files = read_changed_files(session_id)
    if not changed_files:
        cwd = data.get("cwd") or os.getcwd()
        root = git_repo_root(cwd)
        return [root] if root else []
    repo_roots = []
    for path in changed_files:
        root = git_repo_root(os.path.dirname(path) or path)
        if root and root not in repo_roots:
            repo_roots.append(root)
    return repo_roots


def main():
    try:
        data = read_hook_input()
        mode = sys.argv[1] if len(sys.argv) > 1 else ""
        if mode == "mark":
            run_mark(data)
        elif mode == "stop":
            run_stop(data)
    except Exception:
        pass  # fail-open: any hook failure (parse errors, git timeouts, ...)
    sys.exit(0)  # releases the session


if __name__ == "__main__":
    main()
