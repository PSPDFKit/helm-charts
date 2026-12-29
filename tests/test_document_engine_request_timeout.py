"""Run with: python -m unittest discover -s tests -v (requires Helm, PyYAML).

Render the ConfigMap and check that the chart sets no request timeout by default.
"""

from pathlib import Path
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


def request_timeout():
    result = subprocess.run(
        ["helm", "template", "de", str(ROOT / "charts/document-engine"),
         "--show-only", "templates/configmap.yaml"],
        capture_output=True, text=True,
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    return yaml.safe_load(result.stdout)["data"].get("SERVER_REQUEST_TIMEOUT")


class RequestTimeoutTest(unittest.TestCase):
    def test_leaves_the_default_to_document_engine(self):
        # A default here would override Document Engine's 10 minutes for Data Extraction.
        self.assertIsNone(request_timeout())


if __name__ == "__main__":
    unittest.main()
