#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests for plugins/zcode/hooks/ocr_review_gate.py (stdlib only)."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATE = os.path.join(REPO_ROOT, "plugins", "zcode", "hooks", "ocr_review_gate.py")
MINIMAL_PATH = "/usr/bin:/bin"  # keeps git, excludes any user-installed ocr


def run_gate(mode, payload, tmpdir, path=None, raw=None):
    env = dict(os.environ)
    env["TMPDIR"] = tmpdir
    if path is not None:
        env["PATH"] = path
    return subprocess.run(
        [sys.executable, GATE, mode],
        input=raw if raw is not None else json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
    )


class GateTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmpdir = self.tmp.name
        self.marker_dir = os.path.join(self.tmpdir, "ocr-review-pipeline-hook")
        self.repo = self.make_repo("repo")
        self.session = "sess-1"

    def make_repo(self, name):
        path = os.path.join(self.tmpdir, name)
        os.makedirs(path)
        subprocess.run(["git", "init"], cwd=path, capture_output=True, check=True)
        return path

    def repo_root_of(self, path):
        out = subprocess.check_output(
            ["git", "-C", path, "rev-parse", "--show-toplevel"], text=True
        )
        return out.strip()

    def mark(self, file_path, cwd=None, session=None):
        return run_gate(
            "mark",
            {
                "session_id": session or self.session,
                "cwd": cwd or self.repo,
                "tool_input": {"file_path": file_path},
            },
            self.tmpdir,
        )

    def stop(self, session=None, active=False, cwd=None, path=None):
        payload = {"session_id": session or self.session, "cwd": cwd or self.repo}
        if active:
            payload["stop_hook_active"] = True
        return run_gate("stop", payload, self.tmpdir, path=path)

    def read_marker(self, session=None):
        try:
            with open(os.path.join(self.marker_dir, session or self.session)) as f:
                return f.read().strip()
        except OSError:
            return ""

    def read_files(self, session=None):
        try:
            with open(os.path.join(self.marker_dir, (session or self.session) + ".files")) as f:
                return [line.strip() for line in f if line.strip()]
        except OSError:
            return []

    def fake_ocr_path(self):
        bin_dir = os.path.join(self.tmpdir, "bin")
        os.makedirs(bin_dir, exist_ok=True)
        ocr = os.path.join(bin_dir, "ocr")
        with open(ocr, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(ocr, 0o755)
        return bin_dir + os.pathsep + os.environ.get("PATH", "")

    # --- mark ---

    def test_mark_code_file_sets_dirty_and_records(self):
        result = self.mark(os.path.join(self.repo, "a.py"))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.read_marker(), "dirty")
        self.assertEqual(self.read_files(), [os.path.join(self.repo, "a.py")])

    def test_mark_relative_path_joined_with_cwd(self):
        self.mark("src/a.go")
        self.assertEqual(self.read_files(), [os.path.join(self.repo, "src/a.go")])

    def test_mark_doc_file_ignored(self):
        self.mark(os.path.join(self.repo, "notes.md"))
        self.assertEqual(self.read_marker(), "")

    def test_mark_outside_cwd_ignored(self):
        other = os.path.join(self.tmpdir, "elsewhere")
        os.makedirs(other)
        self.mark(os.path.join(other, "a.py"))
        self.assertEqual(self.read_marker(), "")

    def test_mark_missing_fields_noop(self):
        result = run_gate("mark", {}, self.tmpdir)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.read_marker(), "")

    def test_mark_dedupes_repeated_edits(self):
        self.mark(os.path.join(self.repo, "a.py"))
        self.mark(os.path.join(self.repo, "a.py"))
        self.mark(os.path.join(self.repo, "b.py"))
        self.assertEqual(len(self.read_files()), 2)

    # --- stop ---

    def test_stop_without_marker_passes(self):
        result = self.stop()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "")

    def test_stop_blocks_with_repo_root_and_agent(self):
        self.mark(os.path.join(self.repo, "a.py"))
        result = self.stop(path=self.fake_ocr_path())
        decision = json.loads(result.stdout)
        self.assertEqual(decision["decision"], "block")
        self.assertIn(self.repo_root_of(self.repo), decision["reason"])
        self.assertIn("ocr-reviewer", decision["reason"])

    def test_stop_hook_active_flips_reviewed(self):
        self.mark(os.path.join(self.repo, "a.py"))
        result = self.stop(active=True)
        self.assertEqual(result.stdout.strip(), "")
        self.assertEqual(self.read_marker(), "reviewed")

    def test_stop_outside_repo_releases_permanently(self):
        nonrepo = os.path.join(self.tmpdir, "plain")
        os.makedirs(nonrepo)
        self.mark(os.path.join(nonrepo, "a.py"), cwd=nonrepo)
        result = self.stop(cwd=nonrepo)
        self.assertEqual(result.stdout.strip(), "")
        self.assertEqual(self.read_marker(), "reviewed")

    def test_stop_collects_multiple_repo_roots(self):
        repo2 = self.make_repo("repo2")
        self.mark(os.path.join(self.repo, "a.py"))
        self.mark(os.path.join(repo2, "b.go"), cwd=repo2)
        result = self.stop(path=self.fake_ocr_path())
        reason = json.loads(result.stdout)["reason"]
        self.assertIn(self.repo_root_of(self.repo), reason)
        self.assertIn(self.repo_root_of(repo2), reason)

    def test_stop_legacy_marker_falls_back_to_cwd(self):
        os.makedirs(self.marker_dir, exist_ok=True)
        with open(os.path.join(self.marker_dir, self.session), "w") as f:
            f.write("dirty")
        result = self.stop(path=self.fake_ocr_path())
        reason = json.loads(result.stdout)["reason"]
        self.assertIn(self.repo_root_of(self.repo), reason)

    def test_stop_without_ocr_blocks_install_notice_once(self):
        self.mark(os.path.join(self.repo, "a.py"))
        result = self.stop(path=MINIMAL_PATH)
        decision = json.loads(result.stdout)
        self.assertEqual(decision["decision"], "block")
        self.assertIn("npm i -g @alibaba-group/open-code-review", decision["reason"])
        followup = self.stop(active=True, path=MINIMAL_PATH)
        self.assertEqual(followup.stdout.strip(), "")
        self.assertEqual(self.read_marker(), "reviewed")

    def test_fail_open_on_garbage_input(self):
        result = run_gate("stop", None, self.tmpdir, raw="not json at all")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
