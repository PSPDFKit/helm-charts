"""Run with: python -m unittest discover -s tests -v (requires Helm, PyYAML).

Render the Document Engine chart with the `remoteSources` values and the
Azure asset storage service principal values, and check which variables reach
the ConfigMap and the Secret, and which external Secrets the pods load.
"""

import base64
from pathlib import Path
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
CHART = str(ROOT / "charts/document-engine")
ASSET_SP_KEYS = {
    "AZURE_TENANT_ID",
    "AZURE_CLIENT_ID",
    "AZURE_CLIENT_SECRET",
    "AZURE_CLIENT_CERTIFICATE_PATH",
}
MIGRATION_JOB = "templates/storage/storage-migration.Job.yaml"


def helm_template(*args):
    return subprocess.run(
        ["helm", "template", "de", CHART, *args], capture_output=True, text=True,
    )


def flags(prefix, **values):
    args = []
    for key, value in values.items():
        args += ["--set-string", f"{prefix}.{key}={value}"]
    return args


def render(template, *args):
    result = helm_template("--show-only", template, *args)
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return yaml.safe_load(result.stdout)


def configmap(*args):
    return render("templates/configmap.yaml", *args)["data"]


def secret(*args):
    data = render("templates/secret.yaml", *args)["data"] or {}
    return {k: base64.b64decode(v).decode() for k, v in data.items()}


def secret_refs(template, *args):
    doc = render(template, *args)
    container = doc["spec"]["template"]["spec"]["containers"][0]
    return [e["secretRef"]["name"] for e in container["envFrom"] if "secretRef" in e]


def matching(data, keys=None, prefix=None):
    return {k: v for k, v in data.items()
            if (keys and k in keys) or (prefix and k.startswith(prefix))}


AZURE_ASSETS = ["--set", "assetStorage.backendType=azure",
                "--set", "assetStorage.azure.container=documents"]
MIGRATION = ["--set", "database.enabled=true",
             "--set", "database.migrationJob.enabled=true"]


class DefaultsTest(unittest.TestCase):
    def test_nothing_renders_by_default(self):
        for data in (configmap(), secret()):
            self.assertEqual(matching(data, prefix="REMOTE_SOURCE_"), {})
            self.assertEqual(matching(data, keys=ASSET_SP_KEYS), {})

    def test_no_extra_secret_refs_by_default(self):
        self.assertEqual(secret_refs("templates/deployment.yaml"), ["de-document-engine"])
        self.assertEqual(secret_refs(MIGRATION_JOB, *MIGRATION), ["de-document-engine"])


class OlderValuesTest(unittest.TestCase):
    """`helm upgrade --reuse-values` from a chart without the new values."""

    def test_renders_without_remote_sources(self):
        for unset in ("remoteSources", "remoteSources.s3", "remoteSources.azure"):
            with self.subTest(unset=unset):
                result = helm_template("--set", f"{unset}=null", *MIGRATION)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_renders_without_the_azure_service_principal(self):
        unset = [f"assetStorage.azure.{key}=null"
                 for key in ("tenantId", "clientId", "clientSecret", "clientCertificatePath")]
        result = helm_template(*AZURE_ASSETS, *MIGRATION, "--set", "remoteSources=null",
                               "--set", ",".join(unset))
        self.assertEqual(result.returncode, 0, result.stderr)


class SecretOrderTest(unittest.TestCase):
    """Every external Secret set. A later `envFrom` entry overrides an earlier one."""

    ARGS = [
        *MIGRATION,
        *flags("database.postgres", externalSecretName="database", externalAdminSecretName="admin"),
        "--set", "assetStorage.backendType=s3",
        "--set", "assetStorage.backendFallback.enabled=true",
        "--set", "assetStorage.backendFallback.enabledAzure=true",
        "--set", "assetStorage.redis.enabled=true",
        *flags("assetStorage", **{"s3.externalSecretName": "s3", "azure.externalSecretName": "azure",
                                  "redis.externalSecretName": "redis"}),
        *flags("remoteSources", **{"s3.externalSecretName": "remote-s3",
                                   "azure.externalSecretName": "remote-azure"}),
        "--set", "extraEnvFrom[0].secretRef.name=extra",
    ]
    START = ["de-document-engine", "database", "admin"]
    END = ["remote-s3", "remote-azure", "extra"]

    def test_pod(self):
        for template, workload in (("templates/deployment.yaml", "Deployment"),
                                   ("templates/statefulset.yaml", "StatefulSet")):
            with self.subTest(workload=workload):
                self.assertEqual(
                    secret_refs(template, *self.ARGS, "--set", f"workloadType={workload}"),
                    [*self.START, "s3", "azure", "redis", *self.END])

    def test_password_migration_job(self):
        self.assertEqual(secret_refs(MIGRATION_JOB, *self.ARGS),
                         [*self.START, "redis", "s3", *self.END])

    def test_pod_without_the_migration_job_loads_no_admin_secret(self):
        args = [*self.ARGS, "--set", "database.migrationJob.enabled=false"]
        self.assertNotIn("admin", secret_refs("templates/deployment.yaml", *args))

    def test_pod_without_a_database_loads_no_database_secret(self):
        args = [*self.ARGS, "--set", "database.enabled=false"]
        refs = secret_refs("templates/deployment.yaml", *args)
        self.assertNotIn("database", refs)
        self.assertNotIn("admin", refs)


class S3RemoteSourceTest(unittest.TestCase):
    def test_settings_reach_the_configmap(self):
        data = configmap(*flags(
            "remoteSources.s3", region="eu-west-1", host="minio.example.test",
            scheme="http://", roleArn="arn:aws:iam::111122223333:role/reader",
            externalId="ext-id"),
            "--set", "remoteSources.s3.port=9000")
        self.assertEqual(matching(data, prefix="REMOTE_SOURCE_S3_"), {
            "REMOTE_SOURCE_S3_REGION": "eu-west-1",
            "REMOTE_SOURCE_S3_HOST": "minio.example.test",
            "REMOTE_SOURCE_S3_PORT": "9000",
            "REMOTE_SOURCE_S3_SCHEME": "http://",
            "REMOTE_SOURCE_S3_ROLE_ARN": "arn:aws:iam::111122223333:role/reader",
            "REMOTE_SOURCE_S3_EXTERNAL_ID": "ext-id",
        })

    def test_keys_reach_the_secret(self):
        keys = flags("remoteSources.s3", accessKeyId="placeholder-id",
                     secretAccessKey="placeholder-secret")
        self.assertEqual(matching(secret(*keys), prefix="REMOTE_SOURCE_S3_"), {
            "REMOTE_SOURCE_S3_ACCESS_KEY_ID": "placeholder-id",
            "REMOTE_SOURCE_S3_SECRET_ACCESS_KEY": "placeholder-secret",
        })
        self.assertEqual(matching(configmap(*keys), prefix="REMOTE_SOURCE_"), {})

    def test_half_a_key_pair_fails(self):
        for half in ({"accessKeyId": "placeholder-id"},
                     {"secretAccessKey": "placeholder-secret"}):
            with self.subTest(half=half):
                result = helm_template(*flags("remoteSources.s3", **half))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("remoteSources.s3.accessKeyId", result.stderr)

    def test_external_secret(self):
        args = flags("remoteSources.s3", accessKeyId="placeholder-id",
                     externalSecretName="s3-remote")
        self.assertEqual(matching(secret(*args), prefix="REMOTE_SOURCE_"), {})
        self.assertIn("s3-remote", secret_refs("templates/deployment.yaml", *args))
        self.assertIn("s3-remote", secret_refs(MIGRATION_JOB, *MIGRATION, *args))

    def test_schema_rejects_other_schemes(self):
        result = helm_template(*flags("remoteSources.s3", scheme="ftp://"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("/remoteSources/s3/scheme", result.stderr)

    def test_external_secret_name_stays_a_string(self):
        args = flags("remoteSources.s3", externalSecretName="123")
        self.assertIn("123", secret_refs("templates/deployment.yaml", *args))
        self.assertIn("123", secret_refs(MIGRATION_JOB, *MIGRATION, *args))


class AzureRemoteSourceTest(unittest.TestCase):
    def test_settings_reach_the_configmap(self):
        data = configmap(*flags(
            "remoteSources.azure", accountName="sourceacct", tenantId="tenant",
            clientId="client", clientCertificatePath="/certs/remote.pem"))
        self.assertEqual(matching(data, prefix="REMOTE_SOURCE_AZURE_"), {
            "REMOTE_SOURCE_AZURE_ACCOUNT_NAME": "sourceacct",
            "REMOTE_SOURCE_AZURE_TENANT_ID": "tenant",
            "REMOTE_SOURCE_AZURE_CLIENT_ID": "client",
            "REMOTE_SOURCE_AZURE_CLIENT_CERTIFICATE_PATH": "/certs/remote.pem",
        })

    def test_secrets_reach_the_secret(self):
        args = flags("remoteSources.azure", accountKey="cGxhY2Vob2xkZXI=",
                     clientSecret="placeholder-secret")
        self.assertEqual(matching(secret(*args), prefix="REMOTE_SOURCE_AZURE_"), {
            "REMOTE_SOURCE_AZURE_ACCOUNT_KEY": "cGxhY2Vob2xkZXI=",
            "REMOTE_SOURCE_AZURE_CLIENT_SECRET": "placeholder-secret",
        })
        self.assertEqual(matching(configmap(*args), prefix="REMOTE_SOURCE_"), {})

    def test_external_secret(self):
        args = flags("remoteSources.azure", accountKey="cGxhY2Vob2xkZXI=",
                     clientSecret="placeholder-secret", externalSecretName="azure-remote")
        self.assertEqual(matching(secret(*args), prefix="REMOTE_SOURCE_"), {})
        self.assertIn("azure-remote", secret_refs("templates/deployment.yaml", *args))
        self.assertIn("azure-remote", secret_refs(MIGRATION_JOB, *MIGRATION, *args))


class AzureAssetStorageServicePrincipalTest(unittest.TestCase):
    SP = flags("assetStorage.azure", tenantId="tenant", clientId="client",
               clientSecret="placeholder-secret",
               clientCertificatePath="/certs/assets.pem")

    def test_settings_render_with_azure_asset_storage(self):
        self.assertEqual(matching(configmap(*AZURE_ASSETS, *self.SP), keys=ASSET_SP_KEYS), {
            "AZURE_TENANT_ID": "tenant",
            "AZURE_CLIENT_ID": "client",
            "AZURE_CLIENT_CERTIFICATE_PATH": "/certs/assets.pem",
        })
        self.assertEqual(matching(secret(*AZURE_ASSETS, *self.SP), keys=ASSET_SP_KEYS),
                         {"AZURE_CLIENT_SECRET": "placeholder-secret"})

    def test_settings_render_with_azure_fallback(self):
        fallback = ["--set", "assetStorage.backendFallback.enabled=true",
                    "--set", "assetStorage.backendFallback.enabledAzure=true"]
        self.assertEqual(
            set(matching(configmap(*fallback, *self.SP), keys=ASSET_SP_KEYS)),
            {"AZURE_TENANT_ID", "AZURE_CLIENT_ID", "AZURE_CLIENT_CERTIFICATE_PATH"},
        )
        self.assertEqual(set(matching(secret(*fallback, *self.SP), keys=ASSET_SP_KEYS)),
                         {"AZURE_CLIENT_SECRET"})

    def test_nothing_renders_without_azure_asset_storage(self):
        self.assertEqual(matching(configmap(*self.SP), keys=ASSET_SP_KEYS), {})
        self.assertEqual(matching(secret(*self.SP), keys=ASSET_SP_KEYS), {})

    def test_nothing_renders_without_a_database(self):
        args = [*AZURE_ASSETS, *self.SP, "--set", "database.enabled=false"]
        self.assertEqual(matching(configmap(*args), keys=ASSET_SP_KEYS), {})
        self.assertEqual(matching(secret(*args), keys=ASSET_SP_KEYS), {})

    def test_external_secret_holds_the_client_secret(self):
        args = [*AZURE_ASSETS, *self.SP,
                "--set-string", "assetStorage.azure.externalSecretName=azure-assets"]
        self.assertEqual(matching(secret(*args), keys=ASSET_SP_KEYS), {})
        self.assertIn("AZURE_CLIENT_ID", configmap(*args))


if __name__ == "__main__":
    unittest.main()
