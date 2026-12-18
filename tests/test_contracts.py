#!/usr/bin/env python3
# SPDX-License-Identifier: MIT

import importlib.util
import json
import os
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONTRACTS_PATH = os.path.join(REPO_ROOT, "plugins", "zcode", "hooks", "contracts.py")


def load_contracts(testcase):
    if not os.path.exists(CONTRACTS_PATH):
        testcase.fail(f"contracts module missing: {CONTRACTS_PATH}")
    spec = importlib.util.spec_from_file_location("review_workflow_contracts", CONTRACTS_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ContractsTestCase(unittest.TestCase):
    def setUp(self):
        self.contracts = load_contracts(self)

    def valid_mark(self):
        return {
            "schema_version": 1,
            "run_id": "run-1",
            "session_id": "sess-1",
            "files": ["/workspace/src/a.py", "/workspace/src/b.ts"],
            "repositories": ["/workspace"],
        }

    def test_valid_mark(self):
        mark = self.valid_mark()
        self.assertEqual(
            self.contracts.validate_mark(mark, "run-1", "sess-1"),
            mark,
        )

    def test_mark_requires_run_id(self):
        mark = self.valid_mark()
        del mark["run_id"]
        with self.assertRaisesRegex(ValueError, "run_id"):
            self.contracts.validate_mark(mark)

    def test_mark_requires_absolute_files_and_unique_entries(self):
        mark = self.valid_mark()
        mark["files"] = ["src/a.py"]
        with self.assertRaisesRegex(ValueError, "absolute"):
            self.contracts.validate_mark(mark)
        mark = self.valid_mark()
        mark["files"] = ["/workspace/src/a.py", "/workspace/src/a.py"]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.contracts.validate_mark(mark)

    def test_result_checks_status_and_expected_identity(self):
        result = {
            "schema_version": 1,
            "run_id": "run-1",
            "reviewer": "alpha",
            "status": "success",
            "summary": "No findings",
            "findings": [],
        }
        self.assertEqual(
            self.contracts.validate_result(result, "run-1", "alpha"),
            result,
        )
        with self.assertRaisesRegex(ValueError, "run_id"):
            self.contracts.validate_result(result, "run-2", "alpha")
        with self.assertRaisesRegex(ValueError, "reviewer"):
            self.contracts.validate_result(result, "run-1", "beta")
        result["status"] = "unknown"
        with self.assertRaisesRegex(ValueError, "status"):
            self.contracts.validate_result(result)

    def test_failed_result_requires_structured_error(self):
        result = {
            "schema_version": 1,
            "run_id": "run-1",
            "reviewer": "alpha",
            "status": "failed",
            "summary": "Reviewer failed",
            "findings": [],
        }
        with self.assertRaisesRegex(ValueError, "error"):
            self.contracts.validate_result(result)
        result["error"] = {"message": "process exited with 1"}
        self.assertEqual(self.contracts.validate_result(result), result)

    def test_registry_routing(self):
        registry = {
            "default_reviewer": "alpha",
            "reviewers": {
                "alpha": {"zcode_agent": "alpha-agent", "dsh_tool": "alpha_tool"},
                "beta": {"zcode_agent": "beta-agent", "dsh_tool": "beta_tool"},
            },
        }
        self.assertEqual(self.contracts.validate_registry(registry), registry)
        self.assertEqual(self.contracts.select_reviewer(registry), "alpha")
        self.assertEqual(self.contracts.select_reviewer(registry, "beta"), "beta")
        sole = {"reviewers": {"alpha": registry["reviewers"]["alpha"]}}
        self.assertEqual(self.contracts.select_reviewer(sole), "alpha")
        with self.assertRaisesRegex(ValueError, "unknown reviewer"):
            self.contracts.select_reviewer(registry, "missing")

    def test_registry_rejects_invalid_defaults(self):
        with self.assertRaisesRegex(ValueError, "default_reviewer"):
            self.contracts.validate_registry(
                {
                    "default_reviewer": "missing",
                    "reviewers": {
                        "alpha": {"zcode_agent": "alpha-agent", "dsh_tool": "alpha_tool"}
                    },
                }
            )
        with self.assertRaisesRegex(ValueError, "default_reviewer"):
            self.contracts.validate_registry(
                {
                    "reviewers": {
                        "alpha": {"zcode_agent": "alpha-agent", "dsh_tool": "alpha_tool"},
                        "beta": {"zcode_agent": "beta-agent", "dsh_tool": "beta_tool"},
                    }
                }
            )

    def test_schemas_are_valid_json_documents(self):
        for filename in (
            "mark.schema.json",
            "review-result.schema.json",
            "reviewer-registry.schema.json",
        ):
            path = os.path.join(REPO_ROOT, "contracts", filename)
            with open(path, encoding="utf-8") as handle:
                schema = json.load(handle)
            self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")


if __name__ == "__main__":
    unittest.main()
