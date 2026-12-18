"""Run with: python -m unittest discover -s tests -v (requires Helm, PyYAML).

Render the Document Engine Secret without a cluster and check the values
that the chart can generate. Without a cluster, lookup finds no existing
Secret, so these tests cover the value from values, the generated value
and the nutrient.io/generated-keys annotation. The sandbox in the
Document Engine repository covers the value from the existing Secret.
"""

import base64
from pathlib import Path
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
GENERATED = {
    "SECRET_KEY_BASE": ("apiAuth.secretKeyBase", 256),
    "API_AUTH_TOKEN": ("apiAuth.apiToken", 64),
    "DASHBOARD_USERNAME": ("dashboard.auth.username", 32),
    "DASHBOARD_PASSWORD": ("dashboard.auth.password", 64),
}


def render_secret(**values):
    args = []
    for key, value in values.items():
        args += ["--set-string", f"{key}={value}"]
    output = subprocess.check_output(
        ["helm", "template", "de", str(ROOT / "charts/document-engine"),
         "--show-only", "templates/secret.yaml", *args], text=True,
    )
    return yaml.safe_load(output)


def secret_data(**values):
    data = render_secret(**values)["data"]
    return {k: base64.b64decode(v).decode() for k, v in data.items() if k in GENERATED}


def generated_keys(**values):
    annotation = render_secret(**values)["metadata"]["annotations"]["nutrient.io/generated-keys"]
    return set(filter(None, annotation.split(",")))


class GeneratedSecretsTest(unittest.TestCase):
    def test_values_are_used(self):
        values = {path: f"value-of-{key}" for key, (path, _) in GENERATED.items()}
        self.assertEqual(
            secret_data(**values),
            {key: f"value-of-{key}" for key in GENERATED},
        )

    def test_empty_values_generate_random_values(self):
        empty = {path: "" for path, _ in GENERATED.values()}
        first, second = secret_data(**empty), secret_data(**empty)
        for key, (_, length) in GENERATED.items():
            with self.subTest(key=key):
                self.assertEqual(len(first[key]), length)
                self.assertTrue(first[key].isalnum())
                # No existing Secret to read back, as under Argo CD.
                self.assertNotEqual(first[key], second[key])

    def test_default_api_token(self):
        self.assertEqual(secret_data()["API_AUTH_TOKEN"], "secret")

    def test_annotation_lists_generated_keys(self):
        self.assertEqual(generated_keys(), {"SECRET_KEY_BASE", "DASHBOARD_PASSWORD"})
        self.assertEqual(
            generated_keys(**{path: "" for path, _ in GENERATED.values()}),
            set(GENERATED),
        )

    def test_annotation_omits_keys_from_values(self):
        values = {path: "set" for path, _ in GENERATED.values()}
        self.assertEqual(generated_keys(**values), set())

    def test_external_secrets_generate_nothing(self):
        values = {"apiAuth.externalSecret.name": "auth",
                  "dashboard.auth.externalSecret.name": "dashboard"}
        self.assertEqual(secret_data(**values), {})
        self.assertEqual(generated_keys(**values), set())


if __name__ == "__main__":
    unittest.main()
