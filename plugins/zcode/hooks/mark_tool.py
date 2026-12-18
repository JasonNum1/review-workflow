#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Deterministic mark agent tool for review-workflow."""

import argparse
import json
import os
import subprocess
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from contracts import validate_mark

SCHEMA_VERSION = 1
GIT_CHECK_TIMEOUT_SECONDS = 10
CODE_EXTENSIONS = {
    ".java", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".py", ".go", ".rs", ".sql", ".xml", ".yml", ".yaml",
    ".vue", ".html", ".css", ".scss", ".less",
    ".c", ".h", ".cpp", ".hpp", ".cc",
    ".kt", ".php", ".rb", ".swift", ".m", ".mm",
    ".sh", ".bash", ".gradle", ".toml", ".proto",
}


def is_under_dir(path, directory):
    try:
        target = os.path.realpath(path)
        root = os.path.realpath(directory)
        return os.path.commonpath([target, root]) == root
    except (OSError, ValueError):
        return False


def git_repo_root(directory):
    current = os.path.abspath(directory)
    while not os.path.isdir(current):
        parent = os.path.dirname(current)
        if parent == current:
            return ""
        current = parent
    try:
        result = subprocess.run(
            ["git", "-C", current, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=GIT_CHECK_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return os.path.realpath(result.stdout.strip()) if result.returncode == 0 and result.stdout.strip() else ""


def build_mark(events, run_id, session_id):
    files = []
    repositories = []
    seen_files = set()
    seen_repos = set()
    for event in events:
        if not isinstance(event, dict):
            continue
        cwd = event.get("cwd")
        file_path = event.get("file_path")
        if not isinstance(cwd, str) or not cwd or not isinstance(file_path, str) or not file_path:
            continue
        absolute = file_path if os.path.isabs(file_path) else os.path.join(cwd, file_path)
        absolute = os.path.abspath(absolute)
        if os.path.splitext(absolute)[1].lower() not in CODE_EXTENSIONS:
            continue
        if not is_under_dir(absolute, cwd):
            continue
        canonical = os.path.realpath(absolute)
        if canonical not in seen_files:
            seen_files.add(canonical)
            files.append(canonical)
            root = git_repo_root(os.path.dirname(canonical))
            if root and root not in seen_repos:
                seen_repos.add(root)
                repositories.append(root)
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "session_id": session_id,
        "files": files,
        "repositories": repositories,
    }


def read_events(path):
    events = []
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(value, dict):
                    events.append(value)
    except FileNotFoundError:
        pass
    return events


def write_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp_path = f"{path}.{uuid.uuid4().hex}.tmp"
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(temp_path, path)


def run_mark(request_path):
    with open(request_path, encoding="utf-8") as handle:
        request = json.load(handle)
    run_id = request["run_id"]
    session_id = request["session_id"]
    mark = build_mark(read_events(request["events_file"]), run_id, session_id)
    validate_mark(mark, run_id, session_id)
    write_json(request["mark_file"], mark)
    return request["mark_file"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["mark"])
    parser.add_argument("--request", required=True)
    args = parser.parse_args()
    output = run_mark(args.request)
    print(output)


if __name__ == "__main__":
    main()
