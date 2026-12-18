#!/usr/bin/env python3
# SPDX-License-Identifier: MIT

import json
import os
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read_json(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


class MetadataTestCase(unittest.TestCase):
    def test_core_and_marketplace_names_versions_and_sources(self):
        zcode = read_json(os.path.join(REPO_ROOT, "plugins", "zcode", ".zcode-plugin", "plugin.json"))
        self.assertEqual(zcode["name"], "review-workflow")
        self.assertEqual(zcode["version"], "0.2.0")
        self.assertNotIn("ocr", json.dumps(zcode).lower())

        marketplace = read_json(os.path.join(REPO_ROOT, "plugins", "marketplace.json"))
        self.assertEqual(marketplace["name"], "review-workflow")
        plugins = {plugin["name"]: plugin for plugin in marketplace["plugins"]}
        self.assertEqual(set(plugins), {"review-workflow", "ocr-reviewer"})
        for plugin in plugins.values():
            self.assertEqual(plugin["version"], "0.2.0")
            source = os.path.normpath(os.path.join(REPO_ROOT, "plugins", plugin["source"]))
            self.assertTrue(os.path.exists(source), source)

    def test_host_and_integration_package_metadata(self):
        dsh = read_json(os.path.join(REPO_ROOT, "plugins", "dsh", "package.json"))
        self.assertEqual(dsh["name"], "review-workflow-dsh")
        self.assertEqual(dsh["version"], "0.2.0")
        self.assertNotIn("ocr", json.dumps(dsh).lower())

        ocr = read_json(os.path.join(REPO_ROOT, "plugins", "reviewers", "ocr", "package.json"))
        self.assertEqual(ocr["version"], "0.2.0")
        self.assertEqual(ocr["name"], "review-workflow-ocr-integration")

    def test_core_sources_and_docs_have_no_ocr_coupling(self):
        roots = [
            os.path.join(REPO_ROOT, "contracts"),
            os.path.join(REPO_ROOT, "plugins", "zcode"),
            os.path.join(REPO_ROOT, "plugins", "dsh"),
        ]
        files = [
            os.path.join(REPO_ROOT, "tests", "test_contracts.py"),
            os.path.join(REPO_ROOT, "tests", "test_mark_tool.py"),
            os.path.join(REPO_ROOT, "tests", "test_workflow_hook.py"),
            os.path.join(REPO_ROOT, "tests", "fixtures", "fake_reviewer.py"),
        ]
        for root in roots:
            for directory, _, names in os.walk(root):
                for name in names:
                    if name.endswith((".py", ".js", ".mjs", ".json", ".md", ".yml")):
                        files.append(os.path.join(directory, name))
        for path in files:
            with open(path, encoding="utf-8") as handle:
                content = handle.read().lower()
            self.assertNotIn("ocr", content, path)
            self.assertNotIn("ocr-review-pipeline", content, path)

    def test_readme_describes_review_workflow(self):
        with open(os.path.join(REPO_ROOT, "README.md"), encoding="utf-8") as handle:
            content = handle.read()
        self.assertIn("# review-workflow", content)
        self.assertIn("mark-agent", content)
        self.assertIn("default_reviewer", content)


if __name__ == "__main__":
    unittest.main()
