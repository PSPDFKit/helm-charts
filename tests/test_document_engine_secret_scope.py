"""Run with: python -m unittest discover -s tests -v (requires Helm, PyYAML).

Render the `helm test` pods and check which Secrets they load.
"""

from pathlib import Path
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
FULLNAME = "de-document-engine"
TEST_PODS = ["templates/tests/test-api-build.yaml",
             "templates/tests/test-api-documents.yaml"]


def render(template, *args):
    result = subprocess.run(
        ["helm", "template", "de", str(ROOT / "charts/document-engine"),
         "--show-only", template, "--set", "database.enabled=true", *args],
        capture_output=True, text=True,
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def container(template, kind, *args):
    (resource,) = [doc for doc in render(template, *args) if doc["kind"] == kind]
    (main,) = resource["spec"]["containers"]
    return main


def secret_refs(main):
    return [ref["secretRef"]["name"] for ref in main.get("envFrom", []) if "secretRef" in ref]


def api_token_ref(main):
    (env,) = [env for env in main.get("env", []) if env["name"] == "API_AUTH_TOKEN"]
    return env["valueFrom"]["secretKeyRef"]


class TestPodSecretTest(unittest.TestCase):
    def test_loads_only_the_api_token_from_the_chart_secret(self):
        for template in TEST_PODS:
            with self.subTest(template=template):
                main = container(template, "Pod")
                self.assertEqual(secret_refs(main), [])
                self.assertEqual(api_token_ref(main), {"name": FULLNAME, "key": "API_AUTH_TOKEN"})

    def test_loads_the_api_token_from_the_external_secret(self):
        for template in TEST_PODS:
            with self.subTest(template=template):
                main = container(template, "Pod",
                                 "--set", "apiAuth.externalSecret.name=ext",
                                 "--set", "apiAuth.externalSecret.apiTokenKey=TOKEN")
                self.assertEqual(secret_refs(main), [])
                self.assertEqual(api_token_ref(main), {"name": "ext", "key": "TOKEN"})

    def test_external_secret_without_token_key_uses_the_chart_secret(self):
        for template in TEST_PODS:
            with self.subTest(template=template):
                main = container(template, "Pod",
                                 "--set", "apiAuth.externalSecret.name=ext",
                                 "--set", "apiAuth.externalSecret.apiTokenKey=")
                self.assertEqual(api_token_ref(main), {"name": FULLNAME, "key": "API_AUTH_TOKEN"})


if __name__ == "__main__":
    unittest.main()
