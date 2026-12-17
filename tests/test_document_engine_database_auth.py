"""Run with: python -m unittest discover -s tests -v (requires Helm, PyYAML).

Render Document Engine with each `database.postgres.auth` method and check what
reaches the pods: `PGAUTH`, the password variables, and the TLS guard that token
methods need.
"""

import base64
from pathlib import Path
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
CHART = str(ROOT / "charts/document-engine")
PASSWORDS = {"PGPASSWORD", "PG_ADMIN_PASSWORD"}
TLS = ["--set", "database.postgres.tls.enabled=true"]
JOB = ["--set", "database.migrationJob.enabled=true"]


def render(*args):
    return subprocess.run(
        ["helm", "template", "de", CHART, *args], capture_output=True, text=True,
    )


def rendered(*args):
    result = render(*args)
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return result.stdout


def documents(*args):
    return [d for d in yaml.safe_load_all(rendered(*args)) if d]


def find(docs, kind, name="de-document-engine"):
    return next(d for d in docs if d["kind"] == kind and d["metadata"]["name"] == name)


def secret_data(docs):
    data = find(docs, "Secret")["data"]
    return {k: base64.b64decode(v).decode() for k, v in data.items()}


def secret_refs(docs, kind):
    workload = next(d for d in docs if d["kind"] == kind)
    container = workload["spec"]["template"]["spec"]["containers"][0]
    return [ref["secretRef"]["name"] for ref in container["envFrom"] if "secretRef" in ref]


class DatabaseAuthTest(unittest.TestCase):
    def test_password_is_the_default(self):
        docs = documents()
        self.assertNotIn("PGAUTH", find(docs, "ConfigMap")["data"])
        self.assertEqual(
            {k: v for k, v in secret_data(docs).items() if k in PASSWORDS},
            {"PGPASSWORD": "despair", "PG_ADMIN_PASSWORD": "despair"},
        )

    def test_explicit_password_renders_as_the_default(self):
        self.assertEqual(
            rendered("--set", "apiAuth.apiToken=t", "--set", "apiAuth.secretKeyBase=k",
                     "--set", "dashboard.auth.username=u", "--set", "dashboard.auth.password=p",
                     "--set", "database.postgres.auth=password"),
            rendered("--set", "apiAuth.apiToken=t", "--set", "apiAuth.secretKeyBase=k",
                     "--set", "dashboard.auth.username=u", "--set", "dashboard.auth.password=p"),
        )

    def test_missing_method_renders_as_the_default(self):
        # `helm upgrade --reuse-values` from a chart without the value leaves it unset.
        pins = ["--set", "apiAuth.apiToken=t", "--set", "apiAuth.secretKeyBase=k",
                "--set", "dashboard.auth.username=u", "--set", "dashboard.auth.password=p"]
        for tls in ([], TLS):
            with self.subTest(tls=tls):
                self.assertEqual(
                    rendered(*pins, *tls, "--set", "database.postgres.auth=null"),
                    rendered(*pins, *tls),
                )

    def test_token_methods_set_pgauth_and_render_no_password(self):
        for method in ("azure", "aws"):
            for workload in ([], ["--set", "workloadType=StatefulSet"]):
                with self.subTest(method=method, workload=workload):
                    args = ["--set", f"database.postgres.auth={method}", *TLS, *JOB, *workload]
                    docs = documents(*args)
                    self.assertEqual(find(docs, "ConfigMap")["data"]["PGAUTH"], method)
                    data = secret_data(docs)
                    self.assertEqual(
                        {k: data[k] for k in ("PGUSER", "PG_ADMIN_USER")},
                        {"PGUSER": "postgres", "PG_ADMIN_USER": "postgres"},
                    )
                    self.assertEqual(PASSWORDS & data.keys(), set())
                    output = rendered(*args)
                    for name in PASSWORDS:
                        self.assertNotIn(name, output)

    def test_token_methods_need_verified_tls(self):
        for method in ("azure", "aws"):
            for setting in ("tls.enabled=false", "tls.verify=false", "tls.hostVerify=false"):
                with self.subTest(method=method, setting=setting):
                    result = render("--set", f"database.postgres.auth={method}", *TLS,
                                    "--set", f"database.postgres.{setting}")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(
                        f"database.postgres.auth={method} sends a sign-in token, so Document "
                        "Engine only starts with verified TLS", result.stderr,
                    )

    def test_token_method_without_database_renders(self):
        docs = documents("--set", "database.postgres.auth=aws", "--set", "database.enabled=false")
        self.assertNotIn("PGAUTH", find(docs, "ConfigMap")["data"])

    def test_token_method_with_external_secrets(self):
        docs = documents("--set", "database.postgres.auth=aws", *TLS, *JOB,
                         "--set", "database.postgres.externalSecretName=db",
                         "--set", "database.postgres.externalAdminSecretName=db-admin")
        self.assertEqual({k for k in secret_data(docs) if k.startswith("PG")}, set())
        self.assertLessEqual({"db", "db-admin"}, set(secret_refs(docs, "Deployment")))
        self.assertIn("db-admin", secret_refs(docs, "Job"))

    def test_unknown_method_fails_the_schema(self):
        result = render("--set", "database.postgres.auth=kerberos")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("/database/postgres/auth", result.stderr)

    def test_migration_job_loads_the_azure_storage_secret(self):
        docs = documents(*JOB, "--set", "assetStorage.backendType=azure",
                         "--set", "assetStorage.azure.externalSecretName=azure-storage")
        self.assertIn("azure-storage", secret_refs(docs, "Job"))


if __name__ == "__main__":
    unittest.main()
