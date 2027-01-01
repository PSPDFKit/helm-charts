"""Run with: python -m unittest discover -s tests -v (requires Helm, PyYAML).

Render Document Engine with each `database.postgres.auth` method and check how the
application and the migration Job sign in to PostgreSQL.
"""

import base64
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
CHART = str(ROOT / "charts/document-engine")
NAME = "de-document-engine"
JOB = f"{NAME}-db-migration-1"
AZURE_LABEL = "azure.workload.identity/use"
TOKEN_METHODS = ("azure", "aws")
MASKED = ("AZURE_CLIENT_SECRET", "AZURE_CLIENT_CERTIFICATE_PATH")
WORKLOADS = ("Deployment", "StatefulSet")

APP = {
    "serviceAccount": {"name": "app-account", "annotations": {"identity": "app"}},
    "podLabels": {AZURE_LABEL: "true", "team": "documents"},
}
SEPARATE = {
    "enabled": True,
    "username": "migration_role",
    "serviceAccount": {"name": "job-account", "annotations": {"identity": "job"}},
}


def merged(base, extra):
    result = dict(base)
    for key, value in extra.items():
        nested = isinstance(value, dict) and isinstance(result.get(key), dict)
        result[key] = merged(result[key], value) if nested else value
    return result


def values(auth, job=None, **extra):
    base = merged(APP, {"database": {"postgres": {
        "auth": auth, "host": "db.example.com", "username": "app_role"}}})
    if job is not None:
        base = merged(base, {"database": {"migrationJob": job}})
    return merged(base, extra)


def render(config=None, *args, chart=CHART):
    return subprocess.run(
        ["helm", "template", "de", chart, "-f", "-", *args],
        input=yaml.safe_dump(config or {}), capture_output=True, text=True,
    )


def documents(config=None, *args, chart=CHART):
    result = render(config, *args, chart=chart)
    if result.returncode:
        raise AssertionError(result.stderr)
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def find(docs, kind, name=NAME):
    (doc,) = [d for d in docs if d["kind"] == kind and d["metadata"]["name"] == name]
    return doc


def accounts(docs):
    return {d["metadata"]["name"]: d["metadata"].get("annotations")
            for d in docs if d["kind"] == "ServiceAccount"}


def postgres_secret(docs):
    return {key: base64.b64decode(value).decode()
            for key, value in find(docs, "Secret")["data"].items() if key.startswith("PG")}


def pod(docs, kind, name=NAME):
    return find(docs, kind, name)["spec"]["template"]


def main_container(template):
    return template["spec"]["containers"][0]


def env(template):
    return [(e["name"], e.get("value")) for e in main_container(template)["env"]]


def secret_refs(template):
    return [ref["secretRef"]["name"]
            for ref in main_container(template)["envFrom"] if "secretRef" in ref]


class TokenSignInTest(unittest.TestCase):
    def test_sets_the_method_and_verified_tls(self):
        for auth in TOKEN_METHODS:
            with self.subTest(auth=auth):
                config = find(documents(values(auth)), "ConfigMap")["data"]
                self.assertEqual(config["PGAUTH"], auth)
                self.assertEqual(config["PGHOST"], "db.example.com")
                self.assertEqual(config["PGSSL"], "true")
                self.assertEqual(config["PGSSL_DISABLE_VERIFY"], "false")
                self.assertEqual(config["PGSSL_DISABLE_HOSTNAME_VERIFY"], "false")

    def test_passes_disabled_verification_to_the_engine(self):
        for value, variable in (("verify", "PGSSL_DISABLE_VERIFY"),
                                ("hostVerify", "PGSSL_DISABLE_HOSTNAME_VERIFY")):
            with self.subTest(value=value):
                docs = documents(values("aws", database={"postgres": {"tls": {value: False}}}))
                self.assertEqual(find(docs, "ConfigMap")["data"][variable], "true")

    def test_mounts_the_database_ca_in_both_pods(self):
        path = "/certificate-stores-custom/ca.pem"
        docs = documents(values(
            "aws", SEPARATE,
            database={"postgres": {"tls": {"trustFileName": "ca.pem"}}},
            certificateTrust={"customCertificates": [
                {"name": "ca", "path": "ca.pem", "configMap": {"name": "ca", "key": "ca.pem"}}]},
        ))
        self.assertEqual(find(docs, "ConfigMap")["data"]["PGSSL_CA_CERT_PATH"], path)
        for template in (pod(docs, "Deployment"), pod(docs, "Job", JOB)):
            mounts = [m["mountPath"] for m in main_container(template)["volumeMounts"]]
            self.assertIn(path, mounts)

    def test_renders_no_password_or_admin_login_for_the_application(self):
        for auth in TOKEN_METHODS:
            for workload in WORKLOADS:
                with self.subTest(auth=auth, workload=workload):
                    docs = documents(values(auth, SEPARATE, workloadType=workload))
                    self.assertEqual(postgres_secret(docs), {"PGUSER": "app_role"})
                    outside_job = yaml.safe_dump_all(d for d in docs if d["kind"] != "Job")
                    self.assertNotIn("PGPASSWORD", outside_job)
                    self.assertNotIn("PG_ADMIN", outside_job)

    def test_external_secret_replaces_the_generated_login(self):
        docs = documents(values("azure", {"enabled": True}, database={
            "postgres": {"externalSecretName": "db"}}))
        self.assertEqual(postgres_secret(docs), {})
        self.assertEqual(secret_refs(pod(docs, "Job", JOB)), [NAME, "db"])

    def test_without_a_database_renders_no_sign_in(self):
        docs = documents(values("azure", SEPARATE, database={"enabled": False}))
        self.assertNotIn("PGAUTH", find(docs, "ConfigMap")["data"])
        self.assertEqual([d for d in docs if d["kind"] == "Job"], [])
        self.assertEqual(accounts(docs), {"app-account": {"identity": "app"}})


class TokenMigrationJobTest(unittest.TestCase):
    def test_separate_login_reaches_only_the_job(self):
        for auth in TOKEN_METHODS:
            for workload in WORKLOADS:
                with self.subTest(auth=auth, workload=workload):
                    docs = documents(values(auth, SEPARATE, workloadType=workload))
                    app, job = pod(docs, workload), pod(docs, "Job", JOB)
                    self.assertEqual(app["spec"]["serviceAccountName"], "app-account")
                    self.assertEqual(job["spec"]["serviceAccountName"], "job-account")
                    login = [("PG_ADMIN_USER", "migration_role")]
                    if auth == "azure":
                        login += [(name, "") for name in MASKED]
                    self.assertEqual(
                        [e for e in env(job) if e[0].startswith(("PG", "AZURE"))], login)
                    self.assertEqual(env(job)[-len(login):], login)
                    self.assertEqual(accounts(docs), {"app-account": {"identity": "app"},
                                                      "job-account": {"identity": "job"}})
                    self.assertEqual(
                        find(docs, "ConfigMap")["data"]["ENABLE_DATABASE_MIGRATIONS"], "false")

    def test_shared_login_uses_the_application_identity(self):
        for auth in TOKEN_METHODS:
            with self.subTest(auth=auth):
                docs = documents(values(auth, {"enabled": True}))
                job = pod(docs, "Job", JOB)
                self.assertEqual(job["spec"]["serviceAccountName"], "app-account")
                self.assertEqual([e for e in env(job) if e[0].startswith(("PG", "AZURE"))], [])
                self.assertEqual(list(accounts(docs)), ["app-account"])
                self.assertEqual(job["metadata"]["labels"].get(AZURE_LABEL),
                                 "true" if auth == "azure" else None)

    def test_existing_service_accounts_are_only_referenced(self):
        docs = documents(values("aws", SEPARATE, serviceAccount={"create": False}))
        self.assertEqual(accounts(docs), {})
        self.assertEqual(pod(docs, "Deployment")["spec"]["serviceAccountName"], "app-account")
        self.assertEqual(pod(docs, "Job", JOB)["spec"]["serviceAccountName"], "job-account")

    def test_numeric_account_name_stays_a_string(self):
        docs = documents(values("aws", merged(SEPARATE, {"serviceAccount": {"name": "123"}})))
        self.assertIn("123", accounts(docs))
        self.assertEqual(pod(docs, "Job", JOB)["spec"]["serviceAccountName"], "123")

    def test_is_a_release_resource_that_starts_with_the_application(self):
        for auth in TOKEN_METHODS:
            with self.subTest(auth=auth):
                job = find(documents(values(auth, SEPARATE)), "Job", JOB)
                self.assertNotIn("annotations", job["metadata"])
                self.assertNotIn("ttlSecondsAfterFinished", job["spec"])
                self.assertEqual(job["spec"]["template"]["metadata"]["name"], JOB)

    def test_azure_copies_only_the_workload_identity_label(self):
        cases = (
            ("azure", {}, {AZURE_LABEL: "true"}),
            ("azure", {"job": "yes"}, {AZURE_LABEL: "true", "job": "yes"}),
            ("azure", {AZURE_LABEL: "false"}, {AZURE_LABEL: "false"}),
            ("azure", {AZURE_LABEL: ""}, {AZURE_LABEL: ""}),
            ("aws", {}, {}),
        )
        selector = {"document-engine.something/job": "migration",
                    "app.kubernetes.io/instance": "de"}
        for auth, labels, expected in cases:
            with self.subTest(auth=auth, labels=labels):
                docs = documents(values(auth, merged(SEPARATE, {"podLabels": labels})))
                self.assertEqual(pod(docs, "Job", JOB)["metadata"]["labels"],
                                 {**selector, **expected})

    def test_azure_storage_secret_follows_the_shared_azure_identity(self):
        storage = {"azure": {"externalSecretName": "blob"}}
        primary = {**storage, "backendType": "azure"}
        fallback = {**storage, "backendFallback": {"enabled": True, "enabledAzure": True}}
        cases = (
            ("azure", {"enabled": True}, primary, True),
            ("azure", {"enabled": True}, fallback, True),
            ("azure", {"enabled": True}, storage, False),
            ("azure", SEPARATE, primary, False),
            ("aws", {"enabled": True}, primary, False),
        )
        for auth, job, asset_storage, loaded in cases:
            with self.subTest(auth=auth, job=job, storage=asset_storage):
                docs = documents(values(auth, job, assetStorage=asset_storage))
                self.assertEqual("blob" in secret_refs(pod(docs, "Job", JOB)), loaded)

    def test_storage_service_principal_never_replaces_the_job_login(self):
        principal = {"tenantId": "t", "clientId": "c"}
        cases = (
            ({**principal, "clientSecret": "s"}, "Secret", "AZURE_CLIENT_SECRET"),
            ({**principal, "clientCertificatePath": "/sp.pem"}, "ConfigMap",
             "AZURE_CLIENT_CERTIFICATE_PATH"),
            ({**principal, "externalSecretName": "blob"}, None, None),
        )
        for azure, kind, key in cases:
            for job in (SEPARATE, {"enabled": True}):
                with self.subTest(azure=azure, job=job):
                    docs = documents(values("azure", job, assetStorage={
                        "backendType": "azure", "azure": azure}))
                    if kind:
                        self.assertIn(key, find(docs, kind)["data"])
                    app, migration = pod(docs, "Deployment"), pod(docs, "Job", JOB)
                    self.assertEqual([e for e in env(app) if e[0] in MASKED], [])
                    self.assertEqual("blob" in secret_refs(app), kind is None)
                    masks = [(name, "") for name in MASKED] if job is SEPARATE else []
                    self.assertEqual([e for e in env(migration) if e[0] in MASKED], masks)
                    self.assertEqual("blob" in secret_refs(migration),
                                     kind is None and job is not SEPARATE)

    def test_job_takes_its_own_label_when_the_application_has_none(self):
        job = merged(SEPARATE, {"podLabels": {AZURE_LABEL: "true"}})
        config = values("azure", job, assetStorage={"backendType": "azure", "azure": {
            "tenantId": "t", "clientId": "c", "clientSecret": "s"}})
        config["podLabels"] = {"team": "documents"}
        docs = documents(config)
        self.assertNotIn(AZURE_LABEL, pod(docs, "Deployment")["metadata"]["labels"])
        self.assertEqual(pod(docs, "Job", JOB)["metadata"]["labels"][AZURE_LABEL], "true")

    def test_job_login_comes_after_the_extra_variables(self):
        docs = documents(values("azure", SEPARATE, extraEnvs=[
            {"name": "AZURE_CLIENT_SECRET", "value": "customer"}]))
        self.assertIn(("AZURE_CLIENT_SECRET", "customer"), env(pod(docs, "Deployment")))
        self.assertEqual([value for name, value in env(pod(docs, "Job", JOB))
                          if name == "AZURE_CLIENT_SECRET"], ["customer", ""])

    def test_secret_order(self):
        def config(auth, job, postgres):
            return values(
                auth, job, database={"postgres": postgres}, extraEnvFrom=[
                    {"secretRef": {"name": "extra"}}],
                assetStorage={
                    "backendType": "azure", "azure": {"externalSecretName": "blob"},
                    "backendFallback": {"enabled": True, "enabledS3": True},
                    "s3": {"externalSecretName": "s3"},
                    "redis": {"enabled": True, "externalSecretName": "redis"}},
                remoteSources={"s3": {"externalSecretName": "remote-s3"},
                               "azure": {"externalSecretName": "remote-azure"}})

        end = ["remote-s3", "remote-azure", "extra"]
        database = {"externalSecretName": "db"}
        cases = (
            ("password", {"enabled": True}, {**database, "externalAdminSecretName": "admin"},
             ["admin", "s3", "blob", "redis"], ["admin", "redis", "s3"]),
            ("azure", {"enabled": True}, database,
             ["s3", "blob", "redis"], ["blob", "redis", "s3"]),
            ("azure", SEPARATE, database, ["s3", "blob", "redis"], ["redis", "s3"]),
            ("aws", {"enabled": True}, database, ["s3", "blob", "redis"], ["redis", "s3"]),
            ("aws", SEPARATE, database, ["s3", "blob", "redis"], ["redis", "s3"]),
        )
        for auth, job, postgres, app_refs, job_refs in cases:
            with self.subTest(auth=auth, job=job):
                docs = documents(config(auth, job, postgres))
                name = f"{NAME}-db-migration" if auth == "password" else JOB
                self.assertEqual(secret_refs(pod(docs, "Deployment")),
                                 [NAME, "db", *app_refs, *end])
                self.assertEqual(secret_refs(pod(docs, "Job", name)),
                                 [NAME, "db", *job_refs, *end])

    def test_job_name_fits_a_label_at_every_revision(self):
        with tempfile.TemporaryDirectory() as folder:
            chart = Path(folder) / "chart"
            shutil.copytree(CHART, chart)
            (chart / "templates/names.yaml").write_text(
                "kind: Names\nmetadata: {name: names}\nnames:\n"
                "{{- range list 1 10 12345 }}\n"
                '{{- $release := merge (dict "Revision" .) (omit $.Release "Revision") }}\n'
                '- {{ include "document-engine.migrationJob.name" '
                '(dict "Release" $release "Values" $.Values "Chart" $.Chart) }}\n'
                "{{- end }}\n")

            def names(fullname):
                docs = documents(values("azure", SEPARATE, fullnameOverride=fullname),
                                 chart=str(chart))
                return find(docs, "Names", "names")["names"]

            self.assertEqual(names("short"), [f"short-db-migration-{r}" for r in (1, 10, 12345)])
            # 63 characters with the suffix of revision 1
            exact = "a" * 48
            self.assertEqual(names(exact)[0], f"{exact}-db-migration-1")
            for fullname in (exact, "a" * 49, "a" * 63, "a-" * 31 + "a"):
                with self.subTest(fullname=fullname):
                    for name, revision in zip(names(fullname), (1, 10, 12345)):
                        self.assertLessEqual(len(name), 63)
                        self.assertTrue(name.endswith(f"-db-migration-{revision}"), name)
                        self.assertNotIn("--", name)
            self.assertEqual([len(name) for name in names("a" * 63)], [63, 63, 63])
            self.assertNotEqual(names("a" * 60 + "one"), names("a" * 60 + "two"))


class InvalidSettingsTest(unittest.TestCase):
    def assert_fails(self, config, message):
        result = render(config)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr)

    def test_unknown_method(self):
        self.assert_fails(values("kerberos"), "/database/postgres/auth")

    def test_admin_secret_with_a_token(self):
        self.assert_fails(
            values("azure", database={"postgres": {"externalAdminSecretName": "admin"}}),
            "database.postgres.externalAdminSecretName needs auth: password")

    def test_migration_username_with_a_password(self):
        self.assert_fails(values("password", SEPARATE),
                          "database.migrationJob.username needs database.postgres.auth: azure or aws")

    def test_migration_username_without_the_job(self):
        self.assert_fails(values("aws", {**SEPARATE, "enabled": False}),
                          "database.migrationJob.username needs database.migrationJob.enabled: true")

    def test_admin_login_in_the_shared_variables(self):
        sources = ({"value": "admin"},
                   {"valueFrom": {"secretKeyRef": {"name": "db", "key": "user"}}})
        for source in sources:
            with self.subTest(source=source):
                extra = [{"name": "OTHER", "value": "1"}, {"name": "PG_ADMIN_USER", **source}]
                self.assert_fails(values("azure", SEPARATE, extraEnvs=extra),
                                  "Remove PG_ADMIN_USER from extraEnvs")
                for config in (values("azure", {"enabled": True}, extraEnvs=extra),
                               values("password", {"enabled": True}, extraEnvs=extra),
                               values("azure", SEPARATE, extraEnvs=extra,
                                      database={"enabled": False})):
                    self.assertEqual(render(config).returncode, 0)

    def test_half_a_migration_login(self):
        message = ("Set database.migrationJob.username and "
                   "database.migrationJob.serviceAccount.name together")
        for change in ({"username": ""}, {"serviceAccount": {"name": ""}},
                       {"serviceAccount": None}):
            with self.subTest(change=change):
                self.assert_fails(values("aws", merged(SEPARATE, change)), message)

    def test_migration_job_with_the_application_account(self):
        message = "database.migrationJob.serviceAccount.name must differ"
        for account, name in (({}, "app-account"),
                              ({"name": ""}, NAME),
                              ({"name": "", "create": False}, "default")):
            with self.subTest(name=name):
                job = merged(SEPARATE, {"serviceAccount": {"name": name}})
                self.assert_fails(values("azure", job, serviceAccount=account), message)


class PasswordTest(unittest.TestCase):
    PINNED = {"apiAuth": {"apiToken": "t", "secretKeyBase": "k"},
              "dashboard": {"auth": {"username": "u", "password": "p"}}}

    def test_is_the_default(self):
        docs = documents()
        self.assertNotIn("PGAUTH", find(docs, "ConfigMap")["data"])
        self.assertEqual(find(docs, "ConfigMap")["data"]["PGSSL"], "false")
        self.assertEqual(postgres_secret(docs), {
            "PGUSER": "postgres", "PGPASSWORD": "despair",
            "PG_ADMIN_USER": "postgres", "PG_ADMIN_PASSWORD": "despair"})

    def test_tls_and_external_secrets_keep_their_settings(self):
        docs = documents(values("password", database={"postgres": {
            "tls": {"enabled": True, "verify": False},
            "externalAdminSecretName": "admin"}}))
        config = find(docs, "ConfigMap")["data"]
        self.assertEqual(config["PGSSL"], "true")
        self.assertEqual(config["PGSSL_DISABLE_VERIFY"], "true")
        self.assertEqual(postgres_secret(docs), {"PGUSER": "app_role", "PGPASSWORD": "despair"})

    def test_job_stays_a_hook_with_its_secrets(self):
        docs = documents(values(
            "password", {"enabled": True},
            database={"postgres": {"externalAdminSecretName": "admin"}},
            assetStorage={"backendType": "azure", "azure": {"externalSecretName": "blob"}}))
        job = find(docs, "Job", f"{NAME}-db-migration")
        self.assertEqual(job["metadata"]["annotations"], {
            "helm.sh/hook": "post-install,post-upgrade", "helm.sh/hook-weight": "-5"})
        self.assertEqual(job["spec"]["ttlSecondsAfterFinished"], 300)
        self.assertEqual(secret_refs(job["spec"]["template"]), [NAME, "admin"])
        self.assertNotIn(AZURE_LABEL, job["spec"]["template"]["metadata"]["labels"])
        self.assertEqual([e for e in env(job["spec"]["template"])
                          if e[0].startswith(("PG", "AZURE"))], [])

    def test_values_from_an_older_chart_keep_the_password(self):
        # `helm upgrade --reuse-values` leaves values that the older chart did not have unset.
        old = {"database": {"postgres": {"auth": None},
                            "migrationJob": {"enabled": True, "username": None,
                                             "serviceAccount": None}}}
        new = {"database": {"migrationJob": {"enabled": True}}}
        old_render = render(merged(self.PINNED, old))
        self.assertEqual(old_render.returncode, 0, old_render.stderr)
        self.assertEqual(old_render.stdout, render(merged(self.PINNED, new)).stdout)


class ReadmeTest(unittest.TestCase):
    def test_examples_render_a_separate_migration_login(self):
        section = (Path(CHART) / "README.md").read_text().split(
            "### PostgreSQL without a password", 1)[1].split("## Object storage", 1)[0]
        examples = [block.split("```", 1)[0] for block in section.split("```yaml\n")[1:]]
        self.assertEqual(len(examples), 2)
        for auth, example in zip(TOKEN_METHODS, examples):
            for base in ([], ["-f", f"{CHART}/values.simple.yaml"]):
                with self.subTest(auth=auth, base=base):
                    # The example goes last, as in the README's install command.
                    result = subprocess.run(
                        ["helm", "template", "de", CHART, *base, "-f", "-"],
                        input=example, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
                    self.assertFalse([d for d in docs if d["kind"] == "Cluster"])
                    self.assertEqual(find(docs, "ConfigMap")["data"]["PGAUTH"], auth)
                    self.assertEqual(postgres_secret(docs), {"PGUSER": "de-runtime"})
                    app, job = pod(docs, "Deployment"), pod(docs, "Job", JOB)
                    self.assertEqual(app["spec"]["serviceAccountName"], "de-runtime")
                    self.assertEqual(job["spec"]["serviceAccountName"], "de-migrate")
                    self.assertIn(("PG_ADMIN_USER", "de-migrate"), env(job))
                    self.assertEqual(set(accounts(docs)), {"de-runtime", "de-migrate"})
                    for template in (app, job):
                        if auth == "azure":
                            self.assertEqual(template["metadata"]["labels"][AZURE_LABEL], "true")
                        else:
                            self.assertIn(find(docs, "ConfigMap")["data"]["PGSSL_CA_CERT_PATH"],
                                          [m["mountPath"] for m in
                                           main_container(template)["volumeMounts"]])


if __name__ == "__main__":
    unittest.main()
