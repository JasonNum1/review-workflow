#!/usr/bin/env python3
# SPDX-License-Identifier: MIT

import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOKS_DIR = os.path.join(REPO_ROOT, "plugins", "zcode", "hooks")
HOOK = os.path.join(HOOKS_DIR, "workflow_hook.py")
MARK_TOOL = os.path.join(HOOKS_DIR, "mark_tool.py")


def run_cli(script, mode, payload=None, tmpdir=None, extra=()):
    env = dict(os.environ)
    if tmpdir:
        env["TMPDIR"] = tmpdir
    return subprocess.run(
        [sys.executable, script, mode, *extra],
        input=json.dumps(payload) if payload is not None else None,
        capture_output=True,
        text=True,
        env=env,
    )


class MarkToolTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmpdir = self.tmp.name
        self.workspace = os.path.join(self.tmpdir, "workspace")
        os.makedirs(self.workspace)
        self.session = "sess-1"
        self.session_dir = os.path.join(self.tmpdir, "review-workflow", self.session)

    def collect(self, file_path, cwd=None, session=None, tool="Edit"):
        return run_cli(
            HOOK,
            "collect",
            {
                "session_id": session or self.session,
                "cwd": cwd or self.workspace,
                "tool_name": tool,
                "tool_input": {"file_path": file_path},
            },
            self.tmpdir,
        )

    def read_events(self, session=None):
        path = os.path.join(self.session_dir, "events.jsonl")
        if session:
            path = os.path.join(self.tmpdir, "review-workflow", session, "events.jsonl")
        try:
            with open(path, encoding="utf-8") as handle:
                return [json.loads(line) for line in handle if line.strip()]
        except OSError:
            return []

    def write_request(self, events, request_name="run-1"):
        run_dir = os.path.join(self.session_dir, "runs", request_name)
        os.makedirs(run_dir, exist_ok=True)
        events_path = os.path.join(run_dir, "events.jsonl")
        with open(events_path, "w", encoding="utf-8") as handle:
            for event in events:
                handle.write(json.dumps(event) + "\n")
        request = {
            "schema_version": 1,
            "run_id": request_name,
            "session_id": self.session,
            "cwd": self.workspace,
            "reviewer": "alpha",
            "events_file": events_path,
            "mark_file": os.path.join(run_dir, "mark.json"),
            "result_file": os.path.join(run_dir, "result.json"),
        }
        request_path = os.path.join(run_dir, "request.json")
        with open(request_path, "w", encoding="utf-8") as handle:
            json.dump(request, handle)
        return request_path, request["mark_file"]

    def event(self, file_path, cwd=None):
        return {
            "session_id": self.session,
            "cwd": cwd or self.workspace,
            "tool": "Edit",
            "file_path": file_path,
        }

    def run_mark(self, request_path):
        return subprocess.run(
            [sys.executable, MARK_TOOL, "mark", "--request", request_path],
            capture_output=True,
            text=True,
            env={**os.environ, "TMPDIR": self.tmpdir},
        )

    def test_collect_appends_raw_events_and_keeps_sessions_isolated(self):
        first = self.collect("src/a.py")
        second = self.collect("src/b.go", session="sess-2")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        events = self.read_events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["file_path"], "src/a.py")
        self.assertEqual(events[0]["cwd"], self.workspace)
        self.assertEqual(len(self.read_events("sess-2")), 1)

    def test_collect_ignores_missing_fields_and_garbage(self):
        missing = run_cli(HOOK, "collect", {}, self.tmpdir)
        garbage = subprocess.run(
            [sys.executable, HOOK, "collect"],
            input="not-json",
            capture_output=True,
            text=True,
            env={**os.environ, "TMPDIR": self.tmpdir},
        )
        self.assertEqual(missing.returncode, 0)
        self.assertEqual(garbage.returncode, 0)
        self.assertEqual(self.read_events(), [])

    def test_mark_resolves_relative_path_dedupes_and_collects_git_root(self):
        subprocess.run(["git", "init"], cwd=self.workspace, check=True, capture_output=True)
        request, output = self.write_request(
            [
                self.event("src/a.py"),
                self.event(os.path.join(self.workspace, "src/a.py")),
                self.event("src/b.ts"),
            ]
        )
        result = self.run_mark(request)
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(output, encoding="utf-8") as handle:
            mark = json.load(handle)
        repo_root = subprocess.check_output(
            ["git", "-C", self.workspace, "rev-parse", "--show-toplevel"], text=True
        ).strip()
        self.assertEqual(mark["run_id"], "run-1")
        self.assertEqual(mark["session_id"], self.session)
        self.assertEqual(
            mark["files"],
            [
                os.path.realpath(os.path.join(self.workspace, "src/a.py")),
                os.path.realpath(os.path.join(self.workspace, "src/b.ts")),
            ],
        )
        self.assertEqual(mark["repositories"], [os.path.realpath(repo_root)])

    def test_mark_collects_each_git_repository_once(self):
        repo_b = os.path.join(self.tmpdir, "repo-b")
        os.makedirs(repo_b)
        subprocess.run(["git", "init"], cwd=self.workspace, check=True, capture_output=True)
        subprocess.run(["git", "init"], cwd=repo_b, check=True, capture_output=True)
        request, output = self.write_request(
            [
                self.event("src/a.py"),
                self.event("src/b.py"),
                self.event(os.path.join(repo_b, "src/c.py"), cwd=repo_b),
            ]
        )
        result = self.run_mark(request)
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(output, encoding="utf-8") as handle:
            mark = json.load(handle)
        roots = []
        for path in (self.workspace, repo_b):
            roots.append(
                subprocess.check_output(
                    ["git", "-C", path, "rev-parse", "--show-toplevel"], text=True
                ).strip()
            )
        self.assertEqual(mark["repositories"], [os.path.realpath(root) for root in roots])

    def test_mark_filters_documents_extensionless_and_outside_files(self):
        outside = os.path.join(self.tmpdir, "outside")
        os.makedirs(outside)
        request, output = self.write_request(
            [
                self.event("README.md"),
                self.event("Makefile"),
                self.event(os.path.join(outside, "a.py")),
                self.event("config.json"),
                self.event("src/a.py"),
            ]
        )
        result = self.run_mark(request)
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(output, encoding="utf-8") as handle:
            mark = json.load(handle)
        self.assertEqual(mark["files"], [os.path.realpath(os.path.join(self.workspace, "src/a.py"))])
        self.assertEqual(mark["repositories"], [])

    def test_mark_handles_symlinked_cwd(self):
        real = os.path.join(self.tmpdir, "real-workspace")
        os.makedirs(real)
        link = os.path.join(self.tmpdir, "linked-workspace")
        os.symlink(real, link)
        request, output = self.write_request([self.event("src/a.py", cwd=link)])
        result = self.run_mark(request)
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(output, encoding="utf-8") as handle:
            mark = json.load(handle)
        self.assertEqual(mark["files"], [os.path.realpath(os.path.join(real, "src/a.py"))])

    def test_agent_and_hook_registration_are_present(self):
        agent = os.path.join(REPO_ROOT, "plugins", "zcode", "agents", "mark-agent.md")
        self.assertTrue(os.path.isfile(agent))
        with open(os.path.join(HOOKS_DIR, "hooks.json"), encoding="utf-8") as handle:
            hooks = json.load(handle)
        command = hooks["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
        self.assertIn("workflow_hook.py", command)
        self.assertIn(" collect", command)


if __name__ == "__main__":
    unittest.main()
