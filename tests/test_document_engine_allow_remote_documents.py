"""Run with: python -m unittest discover -s tests -v (requires Helm, PyYAML).

Render the Document Engine ConfigMap for each form of
`config.allowRemoteDocuments` and check the schema rejects anything else.
"""

from pathlib import Path
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


def render(*args):
    return subprocess.run(
        ["helm", "template", "de", str(ROOT / "charts/document-engine"),
         "--show-only", "templates/configmap.yaml", *args],
        capture_output=True, text=True,
    )


def set_value(value):
    escaped = value.replace(",", "\\,")
    return ["--set-string", f"config.allowRemoteDocuments={escaped}"]


def allow_remote_documents(*args):
    result = render(*args)
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return yaml.safe_load(result.stdout)["data"]["ALLOW_REMOTE_DOCUMENTS"]


class AllowRemoteDocumentsTest(unittest.TestCase):
    def test_default_is_true(self):
        self.assertEqual(allow_remote_documents(), "true")

    def test_booleans(self):
        self.assertEqual(allow_remote_documents("--set", "config.allowRemoteDocuments=false"), "false")
        self.assertEqual(allow_remote_documents("--set", "config.allowRemoteDocuments=true"), "true")

    def test_source_lists(self):
        for value in ["url", "s3", "azure", "url,s3", "url,s3,azure", "url, azure"]:
            with self.subTest(value=value):
                self.assertEqual(
                    allow_remote_documents(*set_value(value)),
                    value,
                )

    def test_schema_rejects_other_values(self):
        for value in ["bogus", "url,gcs", "url,", ""]:
            with self.subTest(value=value):
                result = render(*set_value(value))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("/config/allowRemoteDocuments", result.stderr)


if __name__ == "__main__":
    unittest.main()
