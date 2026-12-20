"""Render the Document Engine credential sources at each workload boundary."""

import unittest

import yaml

from test_document_engine_database_auth import JOB, TLS, documents, render, secret_data


def pod(docs, kind):
    workload = next(doc for doc in docs if doc["kind"] == kind)
    return workload["spec"]["template"]


def container(docs, kind):
    return pod(docs, kind)["spec"]["containers"][0]


def env(docs, kind):
    return {entry["name"]: entry for entry in container(docs, kind)["env"]}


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
        for name in ("PG_ADMIN_USER", "PG_ADMIN_PASSWORD", "PG_MIGRATION_CREDENTIALS"):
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

    def test_inline_token_auth_retains_current_login(self):
        docs = documents(*TLS, "--set", "database.postgres.auth=aws,database.postgres.adminUsername=inline-admin")
        self.assertFalse(any(doc["kind"] == "Job" for doc in docs))
        self.assertEqual(secret_data(docs)["PG_ADMIN_USER"], "inline-admin")
        self.assertNotIn("PG_MIGRATION_CREDENTIALS", env(docs, "Deployment"))
