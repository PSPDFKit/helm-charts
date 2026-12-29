"""Run with: python -m unittest discover -s tests -v (requires Helm, PyYAML).

Render the ConfigMap and check when the chart sets the request timeout.
"""

from pathlib import Path
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


def request_timeout(*args):
    result = subprocess.run(
        ["helm", "template", "de", str(ROOT / "charts/document-engine"),
         "--show-only", "templates/configmap.yaml", *args],
        capture_output=True, text=True,
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    return yaml.safe_load(result.stdout)["data"].get("SERVER_REQUEST_TIMEOUT")


class RequestTimeoutTest(unittest.TestCase):
    def test_leaves_the_default_to_document_engine(self):
        self.assertIsNone(request_timeout())

    def test_sets_an_explicit_value(self):
        for seconds in (30, 60, 1200):
            with self.subTest(seconds=seconds):
                self.assertEqual(
                    request_timeout("--set", f"config.requestTimeoutSeconds={seconds}"),
                    str(seconds * 1000),
                )


if __name__ == "__main__":
    unittest.main()
