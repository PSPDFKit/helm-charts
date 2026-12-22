"""Run with: python -m unittest discover -s tests -v (requires Helm, PyYAML).

Render the database migration Job and check which Secrets it loads, in order.
A later `envFrom` entry overrides an earlier one.
"""

from pathlib import Path
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
FULLNAME = "de-document-engine"


def env_from(**values):
    values = {"database.enabled": "true", "database.migrationJob.enabled": "true",
              "extraEnvFrom[0].secretRef.name": "extra", **values}
    result = subprocess.run(
        ["helm", "template", "de", str(ROOT / "charts/document-engine"),
         "--show-only", "templates/storage/storage-migration.Job.yaml",
         *(arg for key, value in values.items() for arg in ("--set", f"{key}={value}"))],
        capture_output=True, text=True,
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    (job,) = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    (main,) = job["spec"]["template"]["spec"]["containers"]
    return [(kind, ref["name"]) for source in main["envFrom"] for kind, ref in source.items()]


CHART = [("configMapRef", FULLNAME), ("secretRef", FULLNAME)]
RUNTIME = ("secretRef", "runtime")
ADMIN = ("secretRef", "admin")
EXTRA = ("secretRef", "extra")


class MigrationJobSecretsTest(unittest.TestCase):
    def test_loads_the_runtime_secret_before_the_admin_secret(self):
        self.assertEqual(
            env_from(**{"database.postgres.externalSecretName": "runtime",
                        "database.postgres.externalAdminSecretName": "admin"}),
            [*CHART, RUNTIME, ADMIN, EXTRA])

    def test_loads_the_runtime_secret_without_an_admin_secret(self):
        self.assertEqual(
            env_from(**{"database.postgres.externalSecretName": "runtime"}),
            [*CHART, RUNTIME, EXTRA])

    def test_loads_no_runtime_secret_when_none_is_set(self):
        self.assertEqual(env_from(), [*CHART, EXTRA])
        self.assertEqual(
            env_from(**{"database.postgres.externalAdminSecretName": "admin"}),
            [*CHART, ADMIN, EXTRA])


if __name__ == "__main__":
    unittest.main()
