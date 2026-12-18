#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""ZCode hook for review-workflow event collection and run coordination."""

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from contracts import select_reviewer, validate_registry, validate_result

SCHEMA_VERSION = 1
SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def read_hook_input():
    raw = sys.stdin.read()
    return json.loads(raw) if raw.strip() else {}


def get_field(data, snake, camel):
    return data.get(snake) or data.get(camel)


def get_session_id(data):
    session_id = get_field(data, "session_id", "sessionId") or ""
    return session_id if isinstance(session_id, str) and SESSION_ID_PATTERN.match(session_id) else ""


def state_root():
    return os.path.join(os.environ.get("TMPDIR", tempfile.gettempdir()), "review-workflow")


def session_dir(session_id):
    return os.path.join(state_root(), session_id)


def events_path(session_id):
    return os.path.join(session_dir(session_id), "events.jsonl")


def state_path(session_id):
    return os.path.join(session_dir(session_id), "state.json")


def run_dir(session_id, run_id):
    return os.path.join(session_dir(session_id), "runs", run_id)


@contextlib.contextmanager
def session_lock(session_id):
    os.makedirs(session_dir(session_id), exist_ok=True)
    with open(os.path.join(session_dir(session_id), "lock"), "a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return default


def write_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp_path = f"{path}.{uuid.uuid4().hex}.tmp"
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(temp_path, path)


def read_state(session_id):
    state = read_json(state_path(session_id), {})
    return state if isinstance(state, dict) and isinstance(state.get("status"), str) else {"status": "idle"}


def active_events_size(session_id):
    try:
        return os.path.getsize(events_path(session_id))
    except OSError:
        return 0


def config_path():
    return os.environ.get(
        "REVIEW_WORKFLOW_CONFIG",
        os.path.expanduser("~/.config/review-workflow/config.json"),
    )


def config_hash():
    try:
        with open(config_path(), "rb") as handle:
            content = handle.read()
    except OSError:
        content = b""
    return hashlib.sha256(content).hexdigest()


def read_registry():
    registry = read_json(config_path())
    if registry is None:
        raise ValueError(f"reviewer registry not found or invalid: {config_path()}")
    return validate_registry(registry)


def collect(data):
    session_id = get_session_id(data)
    cwd = data.get("cwd") or ""
    tool_input = data.get("tool_input") or {}
    file_path = tool_input.get("file_path") or tool_input.get("path") or ""
    if not session_id or not isinstance(cwd, str) or not cwd:
        return
    if not isinstance(file_path, str) or not file_path:
        return
    event = {
        "event_id": uuid.uuid4().hex,
        "session_id": session_id,
        "cwd": cwd,
        "tool": get_field(data, "tool_name", "toolName") or "",
        "file_path": file_path,
    }
    with session_lock(session_id):
        with open(events_path(session_id), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")


def coordinator_reason(request, agent_name):
    request_path = os.path.join(os.path.dirname(request["mark_file"]), "request.json")
    hook_path = os.path.abspath(__file__)
    return (
        "A review-workflow run is ready. Perform these steps in order; do not review the changes yourself. "
        "1. Dispatch the deterministic marking agent with the Agent tool: subagent_type=\"mark-agent\". "
        f"Pass only this request path: {request_path}. "
        f"2. Read the resulting manifest: {request['mark_file']}. If marking fails, stop and report the raw error. "
        "If mark.files or mark.repositories is empty, report that no reviewable code changes were marked and stop without dispatching the reviewer. "
        f"3. Otherwise, dispatch the configured reviewer with the Agent tool: subagent_type=\"{agent_name}\". "
        f"Pass {request_path}, {request['mark_file']}, and the required output path {request['result_file']}. "
        "Include a short business context when available. The reviewer must produce the unified result file and must not modify project files. "
        f"4. If the reviewer fails to start, run python3 \"{hook_path}\" fail "
        f"--request \"{request_path}\" --message \"<raw error>\", then report the error. "
        "5. Present the returned status, summary, and findings. Do not apply fixes or commit automatically. "
        "The next stop validates run_id and reviewer before releasing the session."
    )


def dispatch(data, explicit=None):
    session_id = get_session_id(data)
    if not session_id:
        return None
    with session_lock(session_id):
        state = read_state(session_id)
        if state["status"] == "awaiting_result":
            return None
        cwd = data.get("cwd") or os.getcwd()
        size = active_events_size(session_id)
        fingerprint = config_hash()
        if (
            not explicit
            and state["status"] == "notice"
            and state.get("events_size") == size
            and state.get("config_hash") == fingerprint
        ):
            return None
        try:
            registry = read_registry()
            reviewer = select_reviewer(registry, explicit)
        except Exception as error:
            if explicit:
                return {"decision": "block", "reason": f"review-workflow could not select a reviewer: {error}"}
            write_json(
                state_path(session_id),
                {"status": "notice", "events_size": size, "config_hash": fingerprint},
            )
            return {"decision": "block", "reason": f"review-workflow could not select a reviewer: {error}"}
        if size == 0:
            return None

        run_id = uuid.uuid4().hex
        current_run = run_dir(session_id, run_id)
        os.makedirs(current_run, exist_ok=True)
        batch_events = os.path.join(current_run, "events.jsonl")
        os.replace(events_path(session_id), batch_events)
        request = {
            "schema_version": SCHEMA_VERSION,
            "run_id": run_id,
            "session_id": session_id,
            "cwd": cwd,
            "reviewer": reviewer,
            "events_file": batch_events,
            "mark_file": os.path.join(current_run, "mark.json"),
            "result_file": os.path.join(current_run, "result.json"),
        }
        write_json(os.path.join(current_run, "request.json"), request)
        write_json(
            state_path(session_id),
            {"status": "awaiting_result", "run_id": run_id, "reviewer": reviewer},
        )
        agent_name = registry["reviewers"][reviewer]["zcode_agent"]
        return {"decision": "block", "reason": coordinator_reason(request, agent_name)}


def write_failure_result(request, message):
    result = {
        "schema_version": SCHEMA_VERSION,
        "run_id": request["run_id"],
        "reviewer": request["reviewer"],
        "status": "failed",
        "summary": "Review workflow failed",
        "findings": [],
        "error": {"message": message},
    }
    write_json(request["result_file"], result)


def fail_run(request_path, message):
    request = read_json(request_path)
    if not isinstance(request, dict) or not request.get("run_id"):
        raise ValueError("invalid review-workflow request")
    session_id = get_session_id(request)
    if session_id:
        with session_lock(session_id):
            write_failure_result(request, message or "unknown reviewer failure")
    else:
        write_failure_result(request, message or "unknown reviewer failure")


def complete(data):
    session_id = get_session_id(data)
    if not session_id:
        return None
    with session_lock(session_id):
        state = read_state(session_id)
        if state["status"] != "awaiting_result":
            return None
        current_run = run_dir(session_id, state["run_id"])
        fallback = {
            "run_id": state["run_id"],
            "reviewer": state["reviewer"],
            "result_file": os.path.join(current_run, "result.json"),
        }
        request = read_json(os.path.join(current_run, "request.json"))
        valid_request = (
            isinstance(request, dict)
            and request.get("run_id") == state["run_id"]
            and request.get("reviewer") == state["reviewer"]
            and isinstance(request.get("result_file"), str)
            and bool(request["result_file"])
        )
        if not valid_request:
            request = fallback
            error = "request is missing or invalid"
            result = None
        else:
            result = read_json(request["result_file"])
            error = None
            if result is None:
                error = "result is missing or not valid JSON"
            else:
                try:
                    validate_result(result, state["run_id"], state["reviewer"])
                except Exception as validation_error:
                    error = str(validation_error)
        if error:
            write_failure_result(request, error)
            write_json(
                state_path(session_id),
                {"status": "idle", "last_run_id": state["run_id"], "last_status": "failed"},
            )
            return {
                "decision": "block",
                "reason": f"review-workflow could not accept the reviewer result: {error}. Report this failure and do not retry automatically.",
            }
        write_json(
            state_path(session_id),
            {"status": "idle", "last_run_id": state["run_id"], "last_status": result["status"]},
        )
        return None


def run_stop(data):
    session_id = get_session_id(data)
    if not session_id:
        return None
    if read_state(session_id)["status"] == "awaiting_result":
        return complete(data)
    return dispatch(data)


def main():
    try:
        parser = argparse.ArgumentParser()
        parser.add_argument("mode", choices=["collect", "stop", "dispatch", "complete", "fail"])
        parser.add_argument("--request")
        parser.add_argument("--message")
        args = parser.parse_args()
        if args.mode == "fail":
            fail_run(args.request, args.message)
            sys.exit(0)
        data = read_hook_input()
        output = None
        if args.mode == "collect":
            collect(data)
        elif args.mode == "stop":
            output = run_stop(data)
        elif args.mode == "dispatch":
            output = dispatch(data, data.get("reviewer") or None)
        elif args.mode == "complete":
            output = complete(data)
        if output:
            print(json.dumps(output, ensure_ascii=False))
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
