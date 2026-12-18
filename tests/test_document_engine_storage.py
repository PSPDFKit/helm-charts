"""Run with: python -m unittest discover -s tests -v (requires Helm, PyYAML)."""

from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
CHART = ROOT / "charts/document-engine"


def render_workload(values):
    with tempfile.TemporaryDirectory() as directory:
        values_file = Path(directory) / "values.yaml"
        values_file.write_text(yaml.safe_dump(values))
        output = subprocess.check_output(
            ["helm", "template", "de", str(CHART), "-f", str(values_file)],
            text=True,
        )
    resources = list(yaml.safe_load_all(output))
    workload = next(r for r in resources if r and r.get("kind") == values["workloadType"])
    container = next(
        c for c in workload["spec"]["template"]["spec"]["containers"]
        if c["name"] == "document-engine"
    )
    config_names = {
        entry["configMapRef"]["name"] for entry in container["envFrom"]
        if "configMapRef" in entry
    }
    config = next(
        r for r in resources if r and r.get("kind") == "ConfigMap"
        and r["metadata"]["name"] in config_names
    )
    secrets = {
        entry["secretRef"]["name"] for entry in container["envFrom"]
        if "secretRef" in entry
    }
    return config["data"], secrets


def storage_values(workload_type, select_s3=True):
    storage = {
        "s3": {"bucket": "custom-document-bucket", "externalSecretName": "de-s3-secret"},
    }
    if select_s3:
        storage["backendType"] = "s3"
    return {
        "workloadType": workload_type,
        "assetStorage": storage,
        "database": {"postgres": {"externalSecretName": "de-db-secret"}},
    }


class DocumentEngineStorageTest(unittest.TestCase):
    def test_s3_and_database_secrets_reach_both_workloads(self):
        for workload_type in ("Deployment", "StatefulSet"):
            with self.subTest(workload_type=workload_type):
                config, secrets = render_workload(storage_values(workload_type))
                self.assertEqual(config["ASSET_STORAGE_BACKEND"], "s3")
                self.assertEqual(config["ASSET_STORAGE_S3_BUCKET"], "custom-document-bucket")
                self.assertIn("de-s3-secret", secrets)
                self.assertIn("de-db-secret", secrets)

    def test_s3_settings_alone_keep_builtin_backend(self):
        for workload_type in ("Deployment", "StatefulSet"):
            with self.subTest(workload_type=workload_type):
                config, secrets = render_workload(storage_values(workload_type, select_s3=False))
                self.assertEqual(config["ASSET_STORAGE_BACKEND"], "built-in", "Pins the silent built-in fallback; update this test if the chart starts inferring S3 or rejecting this combination.")
                self.assertNotIn("de-s3-secret", secrets)


if __name__ == "__main__":
    unittest.main()
