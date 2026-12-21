"""Render the Document Engine credential sources at each workload boundary."""

import unittest

import yaml

from test_document_engine_database_auth import JOB, TLS, documents, find, render, secret_data


def pod(docs, kind):
    workload = next(doc for doc in docs if doc["kind"] == kind)
    return workload["spec"]["template"]


def container(docs, kind):
    return pod(docs, kind)["spec"]["containers"][0]


def env(docs, kind):
    return {entry["name"]: entry for entry in container(docs, kind)["env"]}


def secret_key_ref(secret, key):
    return {"secretKeyRef": {"name": secret, "key": key}}


def separate_values(*, postgres=None, job=None, **values):
    return yaml.safe_dump({
        **values,
        "database": {
            "migrationJob": {"enabled": True, "credentials": "separate", **(job or {})},
            "postgres": {"externalSecretName": "db-runtime", "externalAdminSecretName": "db-admin", **(postgres or {})},
        },
    })


def migration_values(**settings):
    database = {"migrationJob": {"enabled": True}}
    database.update(settings)
    return yaml.safe_dump({"database": database})


class MigrationCredentialsTest(unittest.TestCase):
    def test_inherit(self):
        for auth in ("password", "aws", "azure"):
            for workload in ("Deployment", "StatefulSet"):
                for source in ("generated", "external"):
                    with self.subTest(auth=auth, workload=workload, source=source):
                        postgres = {"auth": auth, "username": "app"}
                        if source == "external":
                            postgres["externalSecretName"] = "db-runtime"
                        if auth == "password":
                            postgres["password"] = "app-password"
                        migration_job = {"enabled": True}
                        if auth == "password":
                            migration_job["credentials"] = "inherit"
                        values = yaml.safe_dump({
                            "workloadType": workload,
                            "database": {"postgres": postgres, "migrationJob": migration_job},
                            "assetStorage": {
                                "backendType": "s3", "s3": {"externalSecretName": "s3-storage"},
                                "redis": {"enabled": True, "externalSecretName": "redis-storage"},
                            },
                            "extraEnvFrom": [{"secretRef": {"name": "later-env"}}],
                            "extraEnvs": [{"name": "PGUSER", "value": "explicit-user"}],
                        })
                        docs = documents(*TLS, "-f", "-", values=values)
                        data = secret_data(docs)
                        self.assertFalse({"PG_ADMIN_USER", "PG_ADMIN_PASSWORD"} & data.keys())
                        if source == "external":
                            self.assertFalse({"PGUSER", "PGPASSWORD"} & data.keys())
                        else:
                            self.assertEqual(data["PGUSER"], "app")
                            if auth == "password":
                                self.assertEqual(data["PGPASSWORD"], "app-password")
                            else:
                                self.assertNotIn("PGPASSWORD", data)
                        expected_sources = [
                            {"configMapRef": {"name": "de-document-engine"}},
                            {"secretRef": {"name": "de-document-engine"}},
                        ]
                        if source == "external":
                            expected_sources.append({"secretRef": {"name": "db-runtime"}})
                        expected_sources.extend({"secretRef": {"name": name}} for name in (
                            "s3-storage", "redis-storage", "later-env",
                        ))
                        for kind in (workload, "Job"):
                            self.assertEqual(container(docs, kind)["envFrom"], expected_sources)
                            self.assertEqual(env(docs, kind)["PGUSER"]["value"], "explicit-user")
                        self.assertNotIn("PG_RUNTIME_USER", env(docs, "Job"))
                        self.assertEqual(env(docs, "Job")["PG_MIGRATION_CREDENTIALS"]["value"], "inherit")
                        self.assertNotIn("PG_MIGRATION_CREDENTIALS", env(docs, workload))

    def test_inherit_requires_external_keys_without_overriding_envfrom(self):
        for auth in ("password", "aws", "azure"):
            values = yaml.safe_dump({
                "database": {
                    "migrationJob": {"enabled": True, "credentials": "inherit"},
                    "postgres": {"auth": auth, "externalSecretName": "runtime-db"},
                },
                "extraEnvFrom": [{"secretRef": {"name": "later-env"}}],
            })
            docs = documents(*TLS, "-f", "-", values=values)
            for kind in ("Deployment", "Job"):
                with self.subTest(auth=auth, kind=kind):
                    entries = env(docs, kind)
                    self.assertFalse({"PGUSER", "PGPASSWORD"} & entries.keys())
                    required = {"PGUSER"} if auth != "password" else {"PGUSER", "PGPASSWORD"}
                    self.assertEqual({e["valueFrom"]["secretKeyRef"]["key"]
                                      for e in entries.values() if e["name"].startswith("DE_CHECK_PG")}, required)
                    for key in required:
                        self.assertEqual(entries["DE_CHECK_" + key]["valueFrom"], secret_key_ref("runtime-db", key))

    def test_separate_requires_external_runtime_keys_only_on_application(self):
        for kind in ("Deployment", "StatefulSet"):
            for auth in ("password", "aws", "azure"):
                with self.subTest(kind=kind, auth=auth):
                    values = separate_values(
                        workloadType=kind, postgres={"auth": auth},
                        job={"serviceAccountName": "de-migrate"},
                        extraEnvFrom=[{"secretRef": {"name": "later-env"}}],
                    )
                    docs = documents(*TLS, "-f", "-", values=values)
                    for workload in (kind, "Job"):
                        entries = env(docs, workload)
                        self.assertFalse({"PGUSER", "PGPASSWORD"} & entries.keys())
                        refs = {name: e["valueFrom"] for name, e in entries.items()
                                if e.get("valueFrom", {}).get("secretKeyRef", {}).get("name") == "db-runtime"}
                        if workload == "Job":
                            self.assertEqual(refs, {"PG_RUNTIME_USER": secret_key_ref("db-runtime", "PGUSER")})
                        else:
                            keys = ["PGUSER", "PGPASSWORD"] if auth == "password" else ["PGUSER"]
                            self.assertEqual(refs, {"DE_CHECK_" + k: secret_key_ref("db-runtime", k) for k in keys})

    def test_separate_rejects_reused_admin_defaults(self):
        for user, password in (("postgres", "despair"), ("postgres", "new"), ("migrator", "despair")):
            with self.subTest(user=user):
                values = migration_values(migrationJob={"enabled": True, "credentials": "separate"},
                                          postgres={"adminUsername": user, "adminPassword": password})
                result = render("-f", "-", values=values)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("externalAdminSecretName", result.stderr)

    def test_migration_modes_reject_old_image_pins(self):
        for tag in ("1.21.0", "v1.20.4", "1.21.0-1"):
            with self.subTest(tag=tag):
                result = render(*JOB, "--set", "database.migrationJob.credentials=inherit", "--set-string", f"image.tag={tag}")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("1.22.0", result.stderr)
        for tag in ("1.22.0", "1.23.0", "custom"):
            documents(*JOB, "--set", "database.migrationJob.credentials=inherit", "--set-string", f"image.tag={tag}")
        documents(*JOB, "--set-string", "image.tag=1.21.0")

    def test_inherit_does_not_use_explicit_admin_values(self):
        for user, password in (("app", "app-password"), ("other", "other-password")):
            with self.subTest(user=user):
                values = migration_values(
                    migrationJob={"enabled": True, "credentials": "inherit"},
                    postgres={"username": "app", "password": "app-password",
                              "adminUsername": user, "adminPassword": password},
                )
                docs = documents("-f", "-", values=values)
                self.assertEqual(secret_data(docs)["PGUSER"], "app")
                self.assertFalse({"PG_ADMIN_USER", "PG_ADMIN_PASSWORD"} & secret_data(docs).keys())

    def test_inherit_rejects_external_admin_secret(self):
        values = migration_values(
            migrationJob={"enabled": True, "credentials": "inherit"},
            postgres={"externalAdminSecretName": "db-admin"},
        )
        result = render("-f", "-", values=values)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("externalAdminSecretName", result.stderr)

    def test_inherit_rejects_migration_service_account(self):
        values = migration_values(
            migrationJob={"enabled": True, "credentials": "inherit", "serviceAccountName": "migrate"},
        )
        result = render("-f", "-", values=values)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("migrationJob.serviceAccountName", result.stderr)

    def test_inherit_rejects_shared_admin_overrides(self):
        for name in ("PG_ADMIN_USER", "PG_ADMIN_PASSWORD", "PG_MIGRATION_CREDENTIALS", "PG_RUNTIME_USER", "PGAUTH"):
            with self.subTest(name=name):
                values = migration_values(migrationJob={"enabled": True, "credentials": "inherit"})
                result = render("-f", "-", "--set", f"extraEnvs[0].name={name},extraEnvs[0].value=other",
                                values=values)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(name, result.stderr)

    def test_legacy_password_keeps_generated_login(self):
        retained = (
            "--set", "database.postgres.auth=null",
            "--set", "database.postgres.adminUsername=old_admin,database.postgres.adminPassword=old-password",
        )
        for mode in ((), ("--set", "database.migrationJob.credentials=null")):
            for settings in ((), retained):
                with self.subTest(mode=mode, settings=settings):
                    docs = documents(*JOB, *mode, *settings)
                    data = secret_data(docs)
                    self.assertEqual(data["PG_ADMIN_USER"], "old_admin" if settings else "postgres")
                    self.assertEqual(data["PG_ADMIN_PASSWORD"], "old-password" if settings else "despair")
                    self.assertNotIn("PG_MIGRATION_CREDENTIALS", env(docs, "Job"))

    def test_legacy_password_keeps_explicit_empty_admin_values(self):
        docs = documents(*JOB, "--set", "database.postgres.adminUsername=,database.postgres.adminPassword=")
        self.assertEqual(secret_data(docs)["PG_ADMIN_USER"], "")
        self.assertEqual(secret_data(docs)["PG_ADMIN_PASSWORD"], "")

    def test_legacy_job_keeps_storage_envfrom_order(self):
        values = yaml.safe_dump({
            "assetStorage": {"backendType": "s3", "s3": {"externalSecretName": "s3-storage"},
                             "redis": {"enabled": True, "externalSecretName": "redis-storage"}},
            "extraEnvFrom": [{"secretRef": {"name": "later-env"}}],
        })
        docs = documents(*JOB, "-f", "-", values=values)
        for kind, order in (("Deployment", ("s3-storage", "redis-storage")), ("Job", ("redis-storage", "s3-storage"))):
            self.assertEqual(container(docs, kind)["envFrom"][2:], [
                {"secretRef": {"name": name}} for name in (*order, "later-env")
            ])

    def test_legacy_external_grant_uses_required_username_fallback(self):
        values = migration_values(postgres={"externalSecretName": "db-runtime", "externalAdminSecretName": "db-admin"})
        docs = documents("-f", "-", values=values)
        job = container(docs, "Job")
        self.assertEqual(job["envFrom"], [
            {"configMapRef": {"name": "de-document-engine"}},
            {"secretRef": {"name": "de-document-engine"}},
            {"secretRef": {"name": "db-admin"}},
        ])
        self.assertEqual(env(docs, "Job").get("PG_RUNTIME_USER"), {
            "name": "PG_RUNTIME_USER", "valueFrom": {"secretKeyRef": {"name": "db-runtime", "key": "PGUSER"}},
        })
        self.assertNotIn("PGUSER", env(docs, "Job"))
        self.assertNotIn("PG_MIGRATION_CREDENTIALS", env(docs, "Job"))

    def test_migration_credentials_require_enabled_database_job(self):
        for disable in ("migrationJob.enabled=false", "enabled=false"):
            for mode in ("inherit", "separate"):
                with self.subTest(disable=disable, mode=mode):
                    result = render(*JOB, "--set", f"database.{disable},database.migrationJob.credentials={mode}")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("database.migrationJob.credentials", result.stderr)

    def test_invalid_migration_credentials_fail(self):
        for mode in ("admin", "", "legacy"):
            with self.subTest(mode=mode):
                result = render(*JOB, "--set", f"database.migrationJob.credentials={mode}")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("/database/migrationJob/credentials", result.stderr)

    def test_separate_external(self):
        for kind in ("Deployment", "StatefulSet"):
            for grant_source in (None, "admin secret", "later envFrom", "explicit env"):
                with self.subTest(kind=kind, grant_source=grant_source):
                    extra = {"extraEnvFrom": [{"secretRef": {"name": "later-env"}}]}
                    if grant_source == "explicit env":
                        extra["extraEnvs"] = [{"name": "PG_OPERATION_USER", "value": "explicit_grantee"}]
                    docs = documents("-f", "-", values=separate_values(workloadType=kind, **extra))
                    self.assertFalse({"PGUSER", "PGPASSWORD", "PG_ADMIN_USER", "PG_ADMIN_PASSWORD"} & secret_data(docs).keys())
                    self.assertEqual(container(docs, kind)["envFrom"], [
                        {"configMapRef": {"name": "de-document-engine"}},
                        {"secretRef": {"name": "de-document-engine"}},
                        {"secretRef": {"name": "db-runtime"}},
                        {"secretRef": {"name": "later-env"}},
                    ])
                    self.assertFalse({"PG_ADMIN_USER", "PG_ADMIN_PASSWORD", "PG_MIGRATION_CREDENTIALS"} & env(docs, kind).keys())
                    job = container(docs, "Job")
                    self.assertEqual(job["envFrom"], [
                        {"configMapRef": {"name": "de-document-engine"}},
                        {"secretRef": {"name": "de-document-engine"}},
                        {"secretRef": {"name": "db-admin"}},
                        {"secretRef": {"name": "later-env"}},
                    ])
                    job_env = env(docs, "Job")
                    self.assertEqual(job_env["PG_MIGRATION_CREDENTIALS"]["value"], "separate")
                    self.assertFalse({"PGUSER", "PGPASSWORD"} & job_env.keys())
                    self.assertEqual(job_env["PG_RUNTIME_USER"]["valueFrom"], secret_key_ref("db-runtime", "PGUSER"))
                    for key in ("PG_ADMIN_USER", "PG_ADMIN_PASSWORD"):
                        self.assertEqual(job_env[key]["valueFrom"], secret_key_ref("db-admin", key))

                    # Apply the rendered sources in Kubernetes order to synthetic Secret data.
                    secrets = {
                        "de-document-engine": secret_data(docs),
                        "db-runtime": {"PGUSER": "app_role", "PGPASSWORD": "app-password"},
                        "db-admin": {"PG_ADMIN_USER": "migrator", "PG_ADMIN_PASSWORD": "admin-password"},
                        "later-env": {"PGUSER": "existing_role"},
                    }
                    if grant_source == "admin secret":
                        secrets["db-admin"]["PG_OPERATION_USER"] = "admin_grantee"
                    if grant_source == "later envFrom":
                        secrets["later-env"]["PG_OPERATION_USER"] = "later_grantee"
                    effective = {}
                    for source in job["envFrom"]:
                        if "secretRef" in source:
                            effective.update(secrets[source["secretRef"]["name"]])
                    for item in job["env"]:
                        if "value" in item:
                            effective[item["name"]] = item["value"]
                        elif "secretKeyRef" in item.get("valueFrom", {}):
                            ref = item["valueFrom"]["secretKeyRef"]
                            effective[item["name"]] = secrets[ref["name"]][ref["key"]]
                    self.assertEqual(effective["PGUSER"], "existing_role")
                    self.assertEqual(effective["PG_RUNTIME_USER"], "app_role")
                    self.assertEqual(effective["PG_ADMIN_USER"], "migrator")
                    self.assertNotIn("PGPASSWORD", effective)
                    self.assertEqual(effective.get("PG_OPERATION_USER"), {
                        None: None, "admin secret": "admin_grantee", "later envFrom": "later_grantee",
                        "explicit env": "explicit_grantee",
                    }[grant_source])

    def test_separate_external_rejects_role_secret_aliases(self):
        for postgres in (
            {"externalAdminSecretName": "db-runtime"},
            {"externalAdminSecretName": "de-document-engine"},
            {"externalSecretName": "de-document-engine"},
        ):
            with self.subTest(postgres=postgres):
                result = render("-f", "-", values=separate_values(postgres=postgres))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("distinct", result.stderr)

    def test_separate_external_rejects_shared_secret_aliases(self):
        for secret in ("db-runtime", "db-admin"):
            cases = {
                "extraEnvFrom": {"extraEnvFrom": [{"prefix": "ALIAS_", "secretRef": {"name": secret}}]},
                "extraEnvs": {"extraEnvs": [{"name": "ALIAS", "valueFrom": secret_key_ref(secret, "PGPASSWORD")}]},
                "sidecars": {"sidecars": [{"name": "sidecar", "envFrom": [{"secretRef": {"name": secret}}]}]},
                "initContainers": {"initContainers": [{"name": "init", "env": [{"name": "ALIAS", "valueFrom": secret_key_ref(secret, "PGPASSWORD")}]}]},
                "extraVolumes": {"extraVolumes": [{"name": "alias", "secret": {"secretName": secret}}]},
                "certificateTrust": {"certificateTrust": {"customCertificates": [{"name": "ca", "path": "ca.pem", "secret": {"name": secret, "key": "ca.pem"}}]}},
                "assetStorage": {"assetStorage": {"backendType": "azure", "azure": {"externalSecretName": secret}}},
                "remoteSources": {"remoteSources": {"s3": {"externalSecretName": secret}}},
                "documentEngineLicense": {"documentEngineLicense": {"externalSecret": {"name": secret, "key": "license"}}},
            }
            for source, values in cases.items():
                with self.subTest(source=source, secret=secret):
                    result = render("-f", "-", values=separate_values(**values))
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(source, result.stderr)
                    self.assertIn("migration credentials", result.stderr)

    def test_separate_rejects_direct_shared_login_overrides(self):
        for name in ("PGPASSWORD", "PG_ADMIN_USER", "PG_ADMIN_PASSWORD", "PG_MIGRATION_CREDENTIALS", "PG_RUNTIME_USER", "PGAUTH"):
            with self.subTest(name=name):
                values = separate_values(extraEnvs=[{"name": name, "value": "override"}])
                result = render("-f", "-", values=values)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(name, result.stderr)

    def test_generated_boundaries(self):
        for kind in ("Deployment", "StatefulSet"):
            for external in ((), ("runtime",), ("admin",)):
                with self.subTest(kind=kind, external=external):
                    docs = documents("-f", "-", values=separate_values(workloadType=kind, postgres={
                        "externalSecretName": "db-runtime" if "runtime" in external else "",
                        "externalAdminSecretName": "db-admin" if "admin" in external else "",
                        "username": "app", "password": "app-password",
                        "adminUsername": "migrator", "adminPassword": "migration-password",
                    }))
                    keys = {"PGUSER", "PGPASSWORD", "PG_ADMIN_USER", "PG_ADMIN_PASSWORD"}
                    self.assertFalse(keys & secret_data(docs).keys())
                    runtime = "db-runtime" if "runtime" in external else "de-document-engine-db-runtime"
                    admin = "db-admin" if "admin" in external else "de-document-engine-db-admin"
                    expected = {"de-document-engine"}
                    if "runtime" not in external:
                        expected.add(runtime)
                        self.assertEqual(secret_data(docs, runtime), {"PGUSER": "app", "PGPASSWORD": "app-password"})
                    if "admin" not in external:
                        expected.add(admin)
                        self.assertEqual(secret_data(docs, admin), {
                            "PG_ADMIN_USER": "migrator", "PG_ADMIN_PASSWORD": "migration-password",
                        })
                    self.assertEqual({d["metadata"]["name"] for d in docs if d["kind"] == "Secret"}, expected)
                    self.assertEqual(container(docs, kind)["envFrom"][2:], [{"secretRef": {"name": runtime}}])
                    self.assertEqual(container(docs, "Job")["envFrom"][2:],
                                     [{"secretRef": {"name": admin}}] if "admin" in external else [])
                    job_env = env(docs, "Job")
                    self.assertFalse({"PGUSER", "PGPASSWORD"} & job_env.keys())
                    if "runtime" in external:
                        self.assertEqual(job_env["PG_RUNTIME_USER"]["valueFrom"], secret_key_ref(runtime, "PGUSER"))
                    else:
                        self.assertEqual(job_env["PG_RUNTIME_USER"]["value"], "app")
                    for key in ("PG_ADMIN_USER", "PG_ADMIN_PASSWORD"):
                        self.assertEqual(job_env[key]["valueFrom"], secret_key_ref(admin, key))

    def test_generated_separate_requires_explicit_admin_login(self):
        postgres = {"externalAdminSecretName": "", "adminUsername": "migrator", "adminPassword": "migration-password"}
        for setting in ("adminUsername", "adminPassword"):
            for missing in (None, ""):
                with self.subTest(setting=setting, missing=missing):
                    result = render("-f", "-", values=separate_values(postgres={**postgres, setting: missing}))
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(f"database.postgres.{setting}", result.stderr)

    def test_generated_separate_rejects_alias_to_other_generated_secret(self):
        for postgres in (
            {"externalSecretName": "de-document-engine-db-admin", "externalAdminSecretName": ""},
            {"externalSecretName": "", "externalAdminSecretName": "de-document-engine-db-runtime"},
        ):
            with self.subTest(postgres=postgres):
                result = render("-f", "-", values=separate_values(postgres={
                    "adminUsername": "migrator", "adminPassword": "migration-password", **postgres,
                }))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("distinct", result.stderr)

    def test_generated_credential_transitions_do_not_retain_admin_keys(self):
        args = ("--set", "apiAuth.apiToken=t,apiAuth.secretKeyBase=k,dashboard.auth.username=u,dashboard.auth.password=p")
        postgres = {
            "externalSecretName": "", "externalAdminSecretName": "", "username": "app",
            "adminUsername": "old_admin", "adminPassword": "old-password", "password": "app-password",
        }
        deployments = {}
        for mode in (None, "separate", "inherit"):
            with self.subTest(mode=mode):
                docs = documents(*args, "-f", "-", values=separate_values(postgres=postgres, job={"credentials": mode}))
                data = secret_data(docs)
                deployments[mode] = pod(docs, "Deployment")["metadata"]["annotations"]["checksum/secret"]
                if mode is None:
                    self.assertEqual(data["PG_ADMIN_PASSWORD"], "old-password")
                else:
                    self.assertFalse({"PG_ADMIN_USER", "PG_ADMIN_PASSWORD"} & data.keys())
                if mode != "separate":
                    self.assertEqual(data["PGUSER"], "app")
                    self.assertFalse(any(doc["metadata"]["name"].endswith("-db-admin") for doc in docs if doc["kind"] == "Secret"))
        self.assertEqual(len(set(deployments.values())), 3)

    def test_generated_runtime_credential_rotation_changes_checksum(self):
        def annotations(runtime_password, admin_password):
            docs = documents("--set", "apiAuth.apiToken=t,apiAuth.secretKeyBase=k,dashboard.auth.username=u,dashboard.auth.password=p",
                             "-f", "-", values=separate_values(postgres={
                                 "externalSecretName": "", "externalAdminSecretName": "",
                                 "username": "app", "password": runtime_password,
                                 "adminUsername": "migrator", "adminPassword": admin_password,
                             }))
            return pod(docs, "Deployment")["metadata"]["annotations"]

        self.assertNotEqual(annotations("old", "admin"), annotations("new", "admin"))
        self.assertEqual(annotations("old", "admin"), annotations("old", "admin-new"))

    def test_cloud_identity(self):
        for auth, annotation, extra_env in (
            ("aws", "eks.amazonaws.com/role-arn", {"name": "PG_AWS_REGION", "value": "eu-west-1"}),
            ("azure", "azure.workload.identity/client-id", {"name": "PG_AZURE_SCOPE", "value": "https://database.example/.default"}),
        ):
            labels = {"azure.workload.identity/use": "true"} if auth == "azure" else {}
            for generated in (True, False):
                with self.subTest(auth=auth, generated=generated):
                    postgres = {
                        "auth": auth, "host": "postgres.example", "database": "de-db",
                        "tls": {"trustFileName": "database-ca.pem"},
                    }
                    if generated:
                        postgres.update(externalSecretName="", externalAdminSecretName="", username="app", adminUsername="migrator")
                    docs = documents(*TLS, "-f", "-", values=separate_values(
                        postgres=postgres,
                        job={"serviceAccountName": "de-migrate", "podLabels": {**labels, "identity-lane": "migration"}},
                        serviceAccount={"name": "de-runtime", "annotations": {annotation: "runtime-identity"}},
                        extraEnvs=[extra_env],
                        podLabels={**labels, "identity-lane": "runtime"},
                        certificateTrust={"customCertificates": [{
                            "name": "database", "path": "database-ca.pem", "configMap": {"name": "de-ca", "key": "root.pem"},
                        }]},
                    ))
                    app, job = pod(docs, "Deployment"), pod(docs, "Job")
                    self.assertEqual(app["spec"]["serviceAccountName"], "de-runtime")
                    self.assertEqual(job["spec"]["serviceAccountName"], "de-migrate")
                    self.assertEqual(app["metadata"]["labels"]["identity-lane"], "runtime")
                    self.assertEqual(job["metadata"]["labels"]["identity-lane"], "migration")
                    accounts = [d["metadata"] for d in docs if d["kind"] == "ServiceAccount"]
                    self.assertEqual([account["name"] for account in accounts], ["de-runtime"])
                    self.assertEqual(accounts[0]["annotations"], {annotation: "runtime-identity"})
                    cfg = find(docs, "ConfigMap")["data"]
                    self.assertEqual(cfg["PGAUTH"], auth)
                    self.assertEqual(cfg["PGHOST"], "postgres.example")
                    self.assertEqual(cfg["PGDATABASE"], "de-db")
                    self.assertEqual(cfg["PGSSL"], "true")
                    self.assertEqual(cfg["PGSSL_DISABLE_VERIFY"], "false")
                    self.assertEqual(cfg["PGSSL_DISABLE_HOSTNAME_VERIFY"], "false")
                    for kind in ("Deployment", "Job"):
                        if labels:
                            self.assertEqual(pod(docs, kind)["metadata"]["labels"]["azure.workload.identity/use"], "true")
                        self.assertIn(extra_env, container(docs, kind)["env"])
                        self.assertIn(cfg["PGSSL_CA_CERT_PATH"], [mount["mountPath"] for mount in container(docs, kind)["volumeMounts"]])
                        self.assertFalse({"PG_ADMIN_PASSWORD", "PGPASSWORD"} & env(docs, kind).keys())
                    if generated:
                        self.assertEqual(secret_data(docs, "de-document-engine-db-runtime"), {"PGUSER": "app"})
                        self.assertEqual(secret_data(docs, "de-document-engine-db-admin"), {"PG_ADMIN_USER": "migrator"})

    def test_cloud_identity_rejects_missing_or_reused_account(self):
        for auth in ("aws", "azure"):
            for account, root in (
                (None, {}),
                ("de-runtime", {"serviceAccount": {"name": "de-runtime"}}),
                ("de-alias", {"fullnameOverride": "de-alias"}),
                ("default", {"serviceAccount": {"create": False}}),
            ):
                with self.subTest(auth=auth, account=account, root=root):
                    job = {"serviceAccountName": account} if account is not None else {}
                    result = render(*TLS, "-f", "-", values=separate_values(postgres={"auth": auth}, job=job, **root))
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("database.migrationJob.serviceAccountName", result.stderr)

    def test_separate_azure_rejects_shared_storage_identity(self):
        for field in ("tenantId", "clientId", "clientSecret", "clientCertificatePath"):
            with self.subTest(field=field):
                result = render(*TLS, "-f", "-", values=separate_values(
                    postgres={"auth": "azure"}, job={"serviceAccountName": "de-migrate"},
                    assetStorage={"backendType": "azure", "azure": {field: "shared"}},
                ))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("assetStorage.azure", result.stderr)

    def test_cloud_identity_rejects_shared_override(self):
        for auth, names in (
            ("aws", ("PG_AWS_ACCESS_KEY_ID", "PG_AWS_SECRET_ACCESS_KEY", "PG_AWS_ROLE_ARN", "PG_AWS_EXTERNAL_ID",
                     "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_ROLE_ARN", "AWS_WEB_IDENTITY_TOKEN_FILE",
                     "AWS_CONTAINER_CREDENTIALS_FULL_URI", "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "PGAUTH")),
            ("azure", ("PG_AZURE_CLIENT_ID", "PG_AZURE_CLIENT_SECRET", "PG_AZURE_TENANT_ID", "PG_AZURE_CLIENT_CERTIFICATE_PATH",
                       "AZURE_CLIENT_ID", "AZURE_CLIENT_SECRET", "AZURE_CLIENT_CERTIFICATE_PATH", "AZURE_TENANT_ID",
                       "AZURE_FEDERATED_TOKEN_FILE", "IDENTITY_ENDPOINT", "IDENTITY_HEADER", "IDENTITY_SERVER_THUMBPRINT",
                       "IMDS_ENDPOINT", "MSI_ENDPOINT", "PGAUTH")),
        ):
            for name in names:
                with self.subTest(auth=auth, name=name):
                    result = render(*TLS, "-f", "-", values=separate_values(
                        postgres={"auth": auth}, job={"serviceAccountName": "de-migrate"},
                        extraEnvs=[{"name": name, "valueFrom": secret_key_ref("identity", "setting")}],
                    ))
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(f"extraEnvs may not set {name}", result.stderr)

    def test_inherit_token_rejects_shared_password(self):
        result = render(*TLS, *JOB, "--set", "database.postgres.auth=azure",
                        "--set", "extraEnvs[0].name=PGPASSWORD,extraEnvs[0].value=ignored")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("extraEnvs may not set PGPASSWORD", result.stderr)

    def test_inherit_uses_runtime_azure_identity_label_without_selecting_job_as_app(self):
        docs = documents(*TLS, *JOB, "--set", "database.postgres.auth=azure",
                         "--set-string", r"podLabels.azure\.workload\.identity/use=true,podLabels.app-only=value",
                         "--set-string", "database.migrationJob.podLabels.job-only=value")
        app, job = pod(docs, "Deployment"), pod(docs, "Job")
        self.assertEqual(app["spec"]["serviceAccountName"], job["spec"]["serviceAccountName"])
        self.assertEqual(job["metadata"]["labels"].get("azure.workload.identity/use"), "true")
        self.assertEqual(job["metadata"]["labels"]["job-only"], "value")
        self.assertNotIn("app-only", job["metadata"]["labels"])
        self.assertNotIn("app.kubernetes.io/name", job["metadata"]["labels"])

    def test_inherit_azure_allows_null_label_maps(self):
        docs = documents(*TLS, *JOB, "--set", "database.postgres.auth=azure,podLabels=null,deploymentExtraSelectorLabels=null")
        self.assertNotIn("azure.workload.identity/use", pod(docs, "Job")["metadata"]["labels"])

    def test_inherit_rejects_conflicting_azure_identity_label(self):
        label = r"azure\.workload\.identity/use"
        result = render(*TLS, *JOB, "--set", "database.postgres.auth=azure",
                        "--set-string", f"podLabels.{label}=true,database.migrationJob.podLabels.{label}=false")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("azure.workload.identity/use", result.stderr)

    def test_password_migration_can_use_dedicated_service_account(self):
        docs = documents("-f", "-", values=separate_values(job={"serviceAccountName": "de-migrate"}))
        self.assertEqual(pod(docs, "Job")["spec"]["serviceAccountName"], "de-migrate")
        self.assertEqual(pod(docs, "Deployment")["spec"]["serviceAccountName"], "de-document-engine")

    def test_database_disabled_does_not_require_migration_values(self):
        docs = documents("--set", "database.enabled=false,database.migrationJob=null")
        self.assertFalse(any(doc["kind"] == "Job" for doc in docs))
        self.assertNotIn("PGUSER", secret_data(docs))

    def test_inline_token_auth_retains_current_login(self):
        docs = documents(*TLS, "--set", "database.postgres.auth=aws,database.postgres.adminUsername=inline-admin")
        self.assertFalse(any(doc["kind"] == "Job" for doc in docs))
        self.assertEqual(secret_data(docs)["PG_ADMIN_USER"], "inline-admin")
        self.assertNotIn("PG_MIGRATION_CREDENTIALS", env(docs, "Deployment"))
