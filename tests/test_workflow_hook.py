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
FAKE_REVIEWER = os.path.join(REPO_ROOT, "tests", "fixtures", "fake_reviewer.py")


class WorkflowHookTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmpdir = self.tmp.name
        self.workspace = os.path.join(self.tmpdir, "workspace")
        os.makedirs(self.workspace)
        self.session = "sess-1"
        self.session_dir = os.path.join(self.tmpdir, "review-workflow", self.session)
        self.config_path = os.path.join(self.tmpdir, "config.json")
        self.write_config(
            {
                "default_reviewer": "alpha",
                "reviewers": {
                    "alpha": {"zcode_agent": "alpha-agent", "dsh_tool": "alpha_tool"},
                    "beta": {"zcode_agent": "beta-agent", "dsh_tool": "beta_tool"},
                },
            }
        )

    def write_config(self, value):
        with open(self.config_path, "w", encoding="utf-8") as handle:
            json.dump(value, handle)

    def env(self):
        return {
            **os.environ,
            "TMPDIR": self.tmpdir,
            "REVIEW_WORKFLOW_CONFIG": self.config_path,
        }

    def call(self, mode, payload, extra=()):
        return subprocess.run(
            [sys.executable, HOOK, mode, *extra],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=self.env(),
        )

    def collect(self, file_path="src/a.py", session=None):
        result = self.call(
            "collect",
            {
                "session_id": session or self.session,
                "cwd": self.workspace,
                "tool_input": {"file_path": file_path},
            },
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def stop(self, session=None, active=False):
        payload = {"session_id": session or self.session, "cwd": self.workspace}
        if active:
            payload["stop_hook_active"] = True
        result = self.call("stop", payload)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout) if result.stdout.strip() else None

    def read_state(self, session=None):
        path = os.path.join(session or self.session_dir, "state.json")
        if session:
            path = os.path.join(self.tmpdir, "review-workflow", session, "state.json")
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)

    def current_request(self, session=None):
        state = self.read_state(session)
        self.assertEqual(state["status"], "awaiting_result")
        run_id = state["run_id"]
        base = os.path.join(
            self.tmpdir if session else self.session_dir,
            "review-workflow",
            session,
            "runs",
            run_id,
        ) if session else os.path.join(self.session_dir, "runs", run_id)
        with open(os.path.join(base, "request.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def run_mark(self, request):
        result = subprocess.run(
            [sys.executable, MARK_TOOL, "mark", "--request", self.request_path(request)],
            capture_output=True,
            text=True,
            env=self.env(),
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def request_path(self, request):
        return os.path.join(os.path.dirname(request["mark_file"]), "request.json")

    def run_fake(self, request, fail=False, record=None):
        args = [
            sys.executable,
            FAKE_REVIEWER,
            "--request",
            self.request_path(request),
            "--mark",
            request["mark_file"],
            "--output",
            request["result_file"],
        ]
        if fail:
            args.append("--fail")
        if record:
            args.extend(["--record", record])
        result = subprocess.run(args, capture_output=True, text=True, env=self.env())
        self.assertEqual(result.returncode, 0, result.stderr)

    def dispatch_and_mark(self):
        decision = self.stop()
        self.assertEqual(decision["decision"], "block")
        request = self.current_request()
        self.run_mark(request)
        return decision, request

    def test_default_dispatch_and_full_fake_workflow(self):
        self.collect("src/a.py")
        self.collect("src/b.ts")
        decision, request = self.dispatch_and_mark()
        reason = decision["reason"]
        self.assertIn('subagent_type="mark-agent"', reason)
        self.assertIn('subagent_type="alpha-agent"', reason)
        self.assertIn(request["mark_file"], reason)
        record = os.path.join(self.tmpdir, "record.json")
        self.run_fake(request, record=record)
        with open(record, encoding="utf-8") as handle:
            recorded = json.load(handle)
        self.assertEqual(len(recorded["mark"]["files"]), 2)
        self.assertIsNone(self.stop(active=True))
        self.assertEqual(self.read_state()["status"], "idle")
        self.assertIsNone(self.stop())

    def test_explicit_and_sole_reviewer_routing(self):
        self.collect(session="sess-explicit")
        result = self.call(
            "dispatch",
            {"session_id": "sess-explicit", "cwd": self.workspace, "reviewer": "beta"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        state = self.read_state("sess-explicit")
        self.assertEqual(state["reviewer"], "beta")
        self.assertIn('subagent_type="beta-agent"', json.loads(result.stdout)["reason"])

        self.write_config({"reviewers": {"only": {"zcode_agent": "only-agent", "dsh_tool": "only_tool"}}})
        self.collect(session="sess-sole")
        decision = self.stop("sess-sole")
        self.assertEqual(self.read_state("sess-sole")["reviewer"], "only")
        self.assertIn('subagent_type="only-agent"', decision["reason"])

    def test_ambiguous_and_unknown_reviewer_fail_without_loop(self):
        self.write_config(
            {
                "reviewers": {
                    "alpha": {"zcode_agent": "alpha-agent", "dsh_tool": "alpha_tool"},
                    "beta": {"zcode_agent": "beta-agent", "dsh_tool": "beta_tool"},
                }
            }
        )
        self.collect()
        decision = self.stop()
        self.assertIn("default_reviewer", decision["reason"])
        self.assertNotEqual(self.read_state()["status"], "awaiting_result")
        self.assertIsNone(self.stop())

        self.write_config(
            {
                "default_reviewer": "alpha",
                "reviewers": {
                    "alpha": {"zcode_agent": "alpha-agent", "dsh_tool": "alpha_tool"},
                    "beta": {"zcode_agent": "beta-agent", "dsh_tool": "beta_tool"},
                },
            }
        )
        self.collect(session="sess-unknown")
        result = self.call(
            "dispatch",
            {"session_id": "sess-unknown", "cwd": self.workspace, "reviewer": "missing"},
        )
        self.assertIn("unknown reviewer", json.loads(result.stdout)["reason"])

    def test_failed_result_is_accepted_and_releases(self):
        self.collect()
        _, request = self.dispatch_and_mark()
        self.run_fake(request, fail=True)
        self.assertIsNone(self.stop(active=True))
        state = self.read_state()
        self.assertEqual(state["status"], "idle")
        self.assertEqual(state["last_status"], "failed")
        self.assertIsNone(self.stop())

    def test_missing_and_mismatched_result_fail_once_without_loop(self):
        self.collect()
        self.dispatch_and_mark()
        decision = self.stop(active=True)
        self.assertIn("result", decision["reason"])
        state = self.read_state()
        self.assertEqual(state["status"], "idle")
        self.assertEqual(state["last_status"], "failed")
        self.assertIsNone(self.stop())

        self.collect("src/next.py")
        _, request = self.dispatch_and_mark()
        with open(request["result_file"], "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "schema_version": 1,
                    "run_id": "old-run",
                    "reviewer": request["reviewer"],
                    "status": "success",
                    "summary": "stale",
                    "findings": [],
                },
                handle,
            )
        decision = self.stop(active=True)
        self.assertIn("run_id", decision["reason"])
        self.assertEqual(self.read_state()["last_status"], "failed")

    def test_reviewer_start_failure_cli_records_raw_error(self):
        self.collect()
        _, request = self.dispatch_and_mark()
        result = self.call(
            "fail",
            {},
            extra=["--request", self.request_path(request), "--message", "provider-not-found"],
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(request["result_file"], encoding="utf-8") as handle:
            failed = json.load(handle)
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["error"], {"message": "provider-not-found"})
        self.assertIsNone(self.stop(active=True))
        self.assertEqual(self.read_state()["last_status"], "failed")

    def test_new_events_during_review_form_next_batch(self):
        self.collect("src/a.py")
        _, first = self.dispatch_and_mark()
        self.collect("src/new.py")
        self.run_fake(first)
        self.assertIsNone(self.stop(active=True))
        self.assertTrue(os.path.isfile(os.path.join(self.session_dir, "events.jsonl")))

        decision = self.stop()
        self.assertEqual(decision["decision"], "block")
        second = self.current_request()
        self.assertNotEqual(second["run_id"], first["run_id"])
        self.run_mark(second)
        with open(second["mark_file"], encoding="utf-8") as handle:
            mark = json.load(handle)
        self.assertEqual(mark["files"], [os.path.realpath(os.path.join(self.workspace, "src/new.py"))])

    def test_notice_recovers_on_config_fix_and_explicit_retry(self):
        self.write_config(
            {
                "reviewers": {
                    "alpha": {"zcode_agent": "alpha-agent", "dsh_tool": "alpha_tool"},
                    "beta": {"zcode_agent": "beta-agent", "dsh_tool": "beta_tool"},
                }
            }
        )
        self.collect(session="sess-config")
        self.assertIn("default_reviewer", self.stop("sess-config")["reason"])
        self.write_config(
            {
                "default_reviewer": "alpha",
                "reviewers": {
                    "alpha": {"zcode_agent": "alpha-agent", "dsh_tool": "alpha_tool"},
                    "beta": {"zcode_agent": "beta-agent", "dsh_tool": "beta_tool"},
                },
            }
        )
        recovered = self.stop("sess-config")
        self.assertIn('subagent_type="alpha-agent"', recovered["reason"])

        self.write_config(
            {
                "default_reviewer": "alpha",
                "reviewers": {
                    "alpha": {"zcode_agent": "alpha-agent", "dsh_tool": "alpha_tool"},
                    "beta": {"zcode_agent": "beta-agent", "dsh_tool": "beta_tool"},
                },
            }
        )
        self.collect(session="sess-retry")
        self.call("dispatch", {"session_id": "sess-retry", "cwd": self.workspace, "reviewer": "missing"})
        retry = self.call("dispatch", {"session_id": "sess-retry", "cwd": self.workspace, "reviewer": "beta"})
        self.assertIn('subagent_type="beta-agent"', json.loads(retry.stdout)["reason"])

    def test_malformed_request_fails_closed_to_idle(self):
        self.collect()
        _, request = self.dispatch_and_mark()
        with open(self.request_path(request), "w", encoding="utf-8") as handle:
            json.dump({"run_id": request["run_id"]}, handle)
        decision = self.stop(active=True)
        self.assertIsNotNone(decision)
        self.assertEqual(self.read_state()["status"], "idle")
        self.assertEqual(self.read_state()["last_status"], "failed")

    def test_coordinator_uses_absolute_failure_command_and_empty_mark_shortcut(self):
        self.collect()
        decision = self.stop()
        reason = decision["reason"]
        self.assertIn(f'python3 "{HOOK}" fail', reason)
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", reason)
        self.assertIn("mark.files", reason)
        self.assertIn("mark.repositories", reason)

    def test_stop_hook_registers_generic_workflow(self):
        with open(os.path.join(HOOKS_DIR, "hooks.json"), encoding="utf-8") as handle:
            hooks = json.load(handle)
        command = hooks["hooks"]["Stop"][0]["hooks"][0]["command"]
        self.assertIn("workflow_hook.py", command)
        self.assertIn(" stop", command)


if __name__ == "__main__":
    unittest.main()
