#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Validation and reviewer selection for review-workflow contracts."""

import os

SCHEMA_VERSION = 1
SEVERITIES = {"critical", "high", "medium", "low"}
STATUSES = {"success", "failed"}


def _mapping(value, name):
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    return value


def _nonempty(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _absolute_paths(value, name):
    if not isinstance(value, list):
        raise ValueError(f"{name} must be an array")
    seen = set()
    for item in value:
        if not isinstance(item, str) or not os.path.isabs(item):
            raise ValueError(f"{name} entries must be absolute paths")
        if item in seen:
            raise ValueError(f"{name} contains duplicate path: {item}")
        seen.add(item)
    return value


def _identity(value, expected, name):
    if expected is not None and value != expected:
        raise ValueError(f"{name} mismatch: expected {expected}, got {value}")


def validate_mark(data, expected_run_id=None, expected_session_id=None):
    mark = _mapping(data, "mark")
    if mark.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("schema_version must be 1")
    run_id = _nonempty(mark.get("run_id"), "run_id")
    session_id = _nonempty(mark.get("session_id"), "session_id")
    _identity(run_id, expected_run_id, "run_id")
    _identity(session_id, expected_session_id, "session_id")
    _absolute_paths(mark.get("files"), "files")
    _absolute_paths(mark.get("repositories"), "repositories")
    return data


def _validate_finding(finding):
    finding = _mapping(finding, "finding")
    if finding.get("severity") not in SEVERITIES:
        raise ValueError("finding severity is invalid")
    _nonempty(finding.get("path"), "finding path")
    line = finding.get("line")
    if type(line) is not int or line < 1:
        raise ValueError("finding line must be a positive integer")
    _nonempty(finding.get("message"), "finding message")
    _nonempty(finding.get("suggestion"), "finding suggestion")


def validate_result(data, expected_run_id=None, expected_reviewer=None):
    result = _mapping(data, "result")
    if result.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("schema_version must be 1")
    run_id = _nonempty(result.get("run_id"), "run_id")
    reviewer = _nonempty(result.get("reviewer"), "reviewer")
    _identity(run_id, expected_run_id, "run_id")
    _identity(reviewer, expected_reviewer, "reviewer")
    status = result.get("status")
    if status not in STATUSES:
        raise ValueError("status must be success or failed")
    if not isinstance(result.get("summary"), str):
        raise ValueError("summary must be a string")
    findings = result.get("findings")
    if not isinstance(findings, list):
        raise ValueError("findings must be an array")
    for finding in findings:
        _validate_finding(finding)
    if status == "failed":
        error = _mapping(result.get("error"), "error")
        _nonempty(error.get("message"), "error message")
    return data


def validate_registry(data):
    registry = _mapping(data, "registry")
    reviewers = _mapping(registry.get("reviewers"), "reviewers")
    if not reviewers:
        raise ValueError("reviewers must not be empty")
    for name, config in reviewers.items():
        _nonempty(name, "reviewer name")
        config = _mapping(config, f"reviewer {name}")
        _nonempty(config.get("zcode_agent"), f"{name} zcode_agent")
        _nonempty(config.get("dsh_tool"), f"{name} dsh_tool")
        if config.get("dsh_adapter") is not None:
            _nonempty(config["dsh_adapter"], f"{name} dsh_adapter")
    default = registry.get("default_reviewer")
    if default is not None:
        _nonempty(default, "default_reviewer")
        if default not in reviewers:
            raise ValueError(f"default_reviewer is not registered: {default}")
    if default is None and len(reviewers) > 1:
        raise ValueError("default_reviewer is required when multiple reviewers exist")
    return data


def select_reviewer(registry, explicit=None):
    registry = validate_registry(registry)
    reviewers = registry["reviewers"]
    if explicit:
        if explicit not in reviewers:
            raise ValueError(f"unknown reviewer: {explicit}")
        return explicit
    return registry.get("default_reviewer") or next(iter(reviewers))
