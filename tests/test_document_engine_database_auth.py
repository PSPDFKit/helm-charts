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


def render(*args, values=None):
    return subprocess.run(
        ["helm", "template", "de", CHART, *args], input=values, capture_output=True, text=True,
    )


def rendered(*args, values=None):
    result = render(*args, values=values)
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return result.stdout


def documents(*args, values=None):
    return [d for d in yaml.safe_load_all(rendered(*args, values=values)) if d]


def find(docs, kind, name="de-document-engine"):
    return next(d for d in docs if d["kind"] == kind and d["metadata"]["name"] == name)


def secret_data(docs, name="de-document-engine"):
    data = find(docs, "Secret", name)["data"]
    return {k: base64.b64decode(v).decode() for k, v in data.items()}


def secret_refs(docs, kind):
    workload = next(d for d in docs if d["kind"] == kind)
    container = workload["spec"]["template"]["spec"]["containers"][0]
    return [ref["secretRef"]["name"] for ref in container["envFrom"] if "secretRef" in ref]


class DatabaseAuthTest(unittest.TestCase):
    def test_readme_token_examples(self):
        section = (Path(CHART) / "README.md").read_text().split(
            "### Token sign-in to PostgreSQL", 1
        )[1].split("## Object storage", 1)[0]
        examples = [block.split("```", 1)[0] for block in section.split("```yaml\n")[1:]]
        self.assertEqual(len(examples), 3)
        for method, example in zip(("aws", "azure"), examples):
            for base in ([], ["-f", f"{CHART}/values.simple.yaml"]):
                with self.subTest(method=method, base=base):
                    docs = documents(*base, "-f", "-", values=example)
                    self.assertFalse(any(d["kind"] == "Cluster" for d in docs))
                    cfg = find(docs, "ConfigMap")["data"]
                    self.assertEqual(cfg["PGAUTH"], method)
                    self.assertEqual(cfg["PGDATABASE"], "document-engine")
                    host = yaml.safe_load(example)["database"]["postgres"]["host"]
                    self.assertEqual(cfg["PGHOST"], host)
                    self.assertEqual(cfg["PGSSL"], "true")
                    self.assertEqual(cfg["PGSSL_DISABLE_VERIFY"], "false")
                    self.assertEqual(cfg["PGSSL_DISABLE_HOSTNAME_VERIFY"], "false")
                    secret = secret_data(docs)
                    self.assertFalse(PASSWORDS & secret.keys())
                    self.assertEqual(secret["PGUSER"], "document_engine")
                    if method == "azure":
                        mode = yaml.safe_load(example)["database"]["migrationJob"]["credentials"]
                        self.assertEqual(mode, "inherit")
                        self.assertNotIn("PG_ADMIN_USER", secret)
                    else:
                        self.assertEqual(secret["PG_ADMIN_USER"], secret["PGUSER"])
                    pod = find(docs, "Deployment")["spec"]["template"]
                    if method == "aws":
                        env = pod["spec"]["containers"][0]["env"]
                        self.assertIn({"name": "PG_AWS_REGION", "value": "eu-west-1"}, env)
                        path = cfg["PGSSL_CA_CERT_PATH"]
                        mounts = pod["spec"]["containers"][0]["volumeMounts"]
                        self.assertIn(path, [m["mountPath"] for m in mounts])
                    else:
                        job = find(docs, "Job", "de-document-engine-db-migration")
                        for template in (pod, job["spec"]["template"]):
                            self.assertEqual(template["spec"]["serviceAccountName"], "document-engine")
                            self.assertEqual(template["metadata"]["labels"]["azure.workload.identity/use"], "true")

        azure, override = examples[1:]
        docs = documents("-f", "-", values=azure + "\n---\n" + override)
        pod = find(docs, "Deployment")["spec"]["template"]
        job = find(docs, "Job", "de-document-engine-db-migration")["spec"]["template"]
        self.assertEqual(pod["spec"]["serviceAccountName"], "document-engine")
        self.assertEqual(job["spec"]["serviceAccountName"], "document-engine-migrate")
        self.assertEqual(job["metadata"]["labels"]["azure.workload.identity/use"], "true")
        self.assertIn("de-document-engine-db-admin", [e["valueFrom"]["secretKeyRef"]["name"] for e in job["spec"]["containers"][0]["env"]
                       if e["name"] == "PG_ADMIN_USER"])
        self.assertNotIn("de-document-engine-db-admin", secret_refs(docs, "Deployment"))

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
                    self.assertEqual(data["PGUSER"], "postgres")
                    self.assertNotIn("PG_ADMIN_USER", data)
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

    def test_token_method_with_external_runtime_secret(self):
        docs = documents("--set", "database.postgres.auth=aws", *TLS, *JOB,
                         "--set", "database.postgres.externalSecretName=db")
        self.assertEqual({k for k in secret_data(docs) if k.startswith("PG")}, set())
        self.assertEqual(secret_refs(docs, "Deployment"), ["de-document-engine", "db"])
        self.assertEqual(secret_refs(docs, "Job"), ["de-document-engine", "db"])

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
