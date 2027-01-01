"""Render the opt-in shared model preparation and per-replica cache."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

CHART = Path(__file__).resolve().parents[1] / "charts" / "document-engine"
BASE = dict(image={"tag": "1.22.0"},
            documentEngineLicense={"externalSecret": {"name": "de-license", "key": "key"}},
            nodeSelector={"kubernetes.io/hostname": "test-node"})
STATEFUL = dict(BASE, workloadType="StatefulSet")


def render(values, release="qa", chart=CHART):
    return subprocess.run(["helm", "template", release, str(chart), "-f", "-"],
                          input=yaml.safe_dump(values), capture_output=True, text=True)


class ModelCache(unittest.TestCase):
    def documents(self, values, release="qa"):
        result = render(values, release)
        self.assertEqual(result.returncode, 0, result.stderr)
        return [d for d in yaml.safe_load_all(result.stdout) if d]

    def workload(self, values):
        return next(d["spec"] for d in self.documents(values)
                    if d["kind"] in ("Deployment", "StatefulSet"))

    def preparation(self, docs):
        return next(d for d in docs if d["kind"] == "Job"
                    and d["metadata"]["name"].endswith("-prepare"))

    def claim(self, docs):
        return next(d for d in docs if d["kind"] == "PersistentVolumeClaim"
                    and "-models-" in d["metadata"]["name"])

    def test_disabled(self):
        for values in ({}, BASE, STATEFUL):
            docs = self.documents(values)
            self.assertNotIn("/models-cache", str(docs))
            self.assertFalse(any(d["kind"] in ("Job", "PersistentVolumeClaim") for d in docs))

    def test_legacy_reused_values(self):
        # Helm --reuse-values uses the previous chart's values, which lack the
        # new modelCache and progressDeadlineSeconds keys.
        with tempfile.TemporaryDirectory() as directory:
            chart = Path(directory) / CHART.name
            shutil.copytree(CHART, chart, symlinks=True)
            values = yaml.safe_load((chart / "values.yaml").read_text())
            cache = values.pop("modelCache")
            values.pop("progressDeadlineSeconds")
            values["startupProbe"]["failureThreshold"] = 5
            (chart / "values.yaml").write_text(yaml.safe_dump(values))
            for workload in ("Deployment", "StatefulSet"):
                result = render(dict(BASE, workloadType=workload), chart=chart)
                self.assertEqual(result.returncode, 0, result.stderr)
                docs = [d for d in yaml.safe_load_all(result.stdout) if d]
                self.assertFalse(any(d["kind"] in ("Job", "PersistentVolumeClaim") for d in docs))
                spec = next(d["spec"] for d in docs if d["kind"] == workload)
                self.assertNotIn("progressDeadlineSeconds", spec["template"]["spec"])
                self.assertEqual(spec["template"]["spec"]["containers"][0]["startupProbe"]["failureThreshold"], 5)
                self.assertEqual(spec["template"]["spec"]["containers"][0]["imagePullPolicy"], "IfNotPresent")
                if workload == "Deployment":
                    self.assertEqual(spec["progressDeadlineSeconds"], 1500)
                else:
                    self.assertNotIn("progressDeadlineSeconds", spec)

            partial = render(dict(BASE, modelCache={"enabled": True}), chart=chart)
            self.assertNotEqual(partial.returncode, 0)
            self.assertIn("--reset-then-reuse-values", partial.stderr)
            self.assertNotIn("nil pointer", partial.stderr)
            full = render(dict(BASE, modelCache=dict(cache, enabled=True)), chart=chart)
            self.assertEqual(full.returncode, 0, full.stderr)

    def test_deployment_progress_deadline(self):
        for workload in ("Deployment", "StatefulSet"):
            for settings, deadline in (({}, 1500), ({"progressDeadlineSeconds": 1800}, 1800)):
                spec = self.workload(dict(BASE, workloadType=workload, **settings))
                self.assertNotIn("progressDeadlineSeconds", spec["template"]["spec"])
                if workload == "Deployment":
                    self.assertEqual(spec["progressDeadlineSeconds"], deadline)
                else:
                    self.assertNotIn("progressDeadlineSeconds", spec)

    def test_job_and_deployment(self):
        docs = self.documents(dict(BASE, replicaCount=2, modelCache={"enabled": True},
                                   initContainers=[{"name": "custom", "image": "test"}]))
        claim = self.claim(docs)
        job = self.preparation(docs)
        name = claim["metadata"]["name"]
        self.assertEqual(claim["spec"]["accessModes"], ["ReadWriteOnce"])
        self.assertEqual(claim["spec"]["resources"]["requests"]["storage"], "27Gi")
        self.assertEqual(claim["metadata"]["annotations"]["helm.sh/resource-policy"], "keep")
        self.assertNotIn("before-hook-creation", claim["metadata"]["annotations"]["helm.sh/hook-delete-policy"])
        self.assertEqual(job["metadata"]["annotations"]["helm.sh/hook"], "pre-install,pre-upgrade")
        self.assertLess(int(claim["metadata"]["annotations"]["helm.sh/hook-weight"]),
                        int(job["metadata"]["annotations"]["helm.sh/hook-weight"]))
        preparation = job["spec"]["template"]["spec"]
        init = preparation["containers"][0]
        self.assertIn("/sbin/pspdfkit warmup\ntouch", init["args"][-1])
        self.assertIn("test -f /models-cache/.nutrient-models-ready", init["args"][-1])
        self.assertEqual(init["env"][0]["valueFrom"]["secretKeyRef"], {"name": "de-license", "key": "key"})
        self.assertEqual(preparation["volumes"][0]["persistentVolumeClaim"], {"claimName": name})
        self.assertFalse(init["volumeMounts"][0].get("readOnly", False))
        deploy = next(d for d in docs if d["kind"] == "Deployment")
        self.assertEqual(deploy["spec"]["replicas"], 2)
        pod = deploy["spec"]["template"]["spec"]
        custom, check = pod["initContainers"]
        self.assertEqual(custom["name"], "custom")
        self.assertEqual(check["name"], "check-prepared-models")
        self.assertIn("/prepared-models/.nutrient-models-ready", check["args"][-1])
        self.assertEqual(check["volumeMounts"], [{"name": "prepared-models", "mountPath": "/prepared-models", "readOnly": True}])
        main = pod["containers"][0]
        self.assertEqual(init["image"], main["image"])
        self.assertIn({"name": "models", "emptyDir": {"sizeLimit": "27Gi"}}, pod["volumes"])
        self.assertIn({"name": "prepared-models", "persistentVolumeClaim": {
            "claimName": name, "readOnly": True}}, pod["volumes"])
        self.assertIn({"name": "MODELS_PATH", "value": "/prepared-models/Nutrient/NativeSDK"}, main["env"])
        self.assertNotIn("MODELS_ALLOW_DOWNLOAD", {entry["name"] for entry in main["env"]})
        self.assertNotIn("MODELS_WARMUP_ON_STARTUP", {entry["name"] for entry in main["env"]})
        self.assertIn({"name": "models", "mountPath": "/models-cache"}, main["volumeMounts"])
        self.assertNotIn("app.kubernetes.io/name", job["spec"]["template"]["metadata"]["labels"])

    def test_inline_license_hook(self):
        docs = self.documents(dict(BASE, documentEngineLicense={"activationKey": "example-key"},
                                   modelCache={"enabled": True}))
        job = self.preparation(docs)
        pod = job["spec"]["template"]["spec"]
        ref = pod["containers"][0]["env"][0]["valueFrom"]["secretKeyRef"]
        secret = next(d for d in docs if d["kind"] == "Secret" and d["metadata"]["name"] == ref["name"])
        self.assertIn("pre-install", secret["metadata"]["annotations"]["helm.sh/hook"])
        self.assertEqual(secret["data"][ref["key"]], "ZXhhbXBsZS1rZXk=")
        account = next(d for d in docs if d["kind"] == "ServiceAccount"
                       and d["metadata"]["name"] == pod["serviceAccountName"])
        self.assertIn("pre-install", account["metadata"]["annotations"]["helm.sh/hook"])
        self.assertNotIn("envFrom", pod["containers"][0])

    def test_versioned_claim(self):
        base = dict(BASE, modelCache={"enabled": True})
        claim = self.claim(self.documents(base))["metadata"]["name"]
        self.assertEqual(self.claim(self.documents(dict(base, replicaCount=3)))["metadata"]["name"], claim)
        for change in ({"image": {"tag": "1.22.1"}},
                       {"documentEngineLicense": {"activationKey": "changed"}},
                       {"modelCache": {"enabled": True, "revision": "new-secret"}},
                       {"modelCache": {"enabled": True, "storageClassName": "shared", "accessModes": ["ReadWriteMany"]}},
                       {"modelCache": {"enabled": True, "profile": "gpu", "accessModes": ["ReadWriteMany"]}, "resources": {"limits": {"nvidia.com/gpu": 1}}}):
            self.assertNotEqual(self.claim(self.documents(dict(base, **change)))["metadata"]["name"], claim)
        long_docs = self.documents(base, release="a" * 50)
        for resource in (self.claim(long_docs), self.preparation(long_docs)):
            self.assertLessEqual(len(resource["metadata"]["name"]), 63)

    def test_gpu_job_does_not_reserve_gpu(self):
        resources = {"limits": {"nvidia.com/gpu": 1, "memory": "3Gi"}, "requests": {"nvidia.com/gpu": 1, "cpu": "2"}}
        docs = self.documents(dict(BASE, resources=resources, nodeSelector={}, modelCache={"enabled": True, "profile": "gpu", "accessModes": ["ReadWriteMany"]}))
        prepare = self.preparation(docs)["spec"]["template"]["spec"]["containers"][0]
        main = next(d for d in docs if d["kind"] == "Deployment")["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(prepare["resources"], {"limits": {"memory": "3Gi"}, "requests": {"cpu": "2"}})
        self.assertEqual(main["resources"], resources)
        self.assertIn({"name": "MAESTRO_WARMUP_INCLUDE_CUDA_RUNTIME", "value": "1"}, prepare["env"])
        for container in (prepare, main):
            self.assertIn({"name": "DATA_EXTRACTION_USE_CPU", "value": "false"}, container["env"])

    def test_job_local_storage_requires_same_node(self):
        for profile, resources in [("cpu", {}), ("gpu", {"limits": {"nvidia.com/gpu": 1}})]:
            for workload in ("Deployment", "StatefulSet"):
                with self.subTest(profile=profile, workload=workload):
                    values = dict(BASE, workloadType=workload, resources=resources, nodeSelector={},
                                  modelCache={"enabled": True, "profile": profile})
                    result = render(values)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Model preparation Job requires modelCache.accessModes containing ReadWriteMany", result.stderr)
                    values["nodeSelector"] = {"nodepool": "general"}
                    self.assertNotEqual(render(values).returncode, 0)
                    values["nodeSelector"] = {"kubernetes.io/hostname": "test-node"}
                    docs = self.documents(values)
                    job = self.preparation(docs)["spec"]["template"]["spec"]
                    main = next(d for d in docs if d["kind"] == workload)["spec"]["template"]["spec"]
                    self.assertEqual(job["nodeSelector"], main["nodeSelector"])
                    self.assertEqual(job["nodeSelector"], {"kubernetes.io/hostname": "test-node"})
                    values["nodeSelector"] = {}
                    values["modelCache"]["accessModes"] = ["ReadWriteMany"]
                    self.assertEqual(self.claim(self.documents(values))["spec"]["accessModes"], ["ReadWriteMany"])

    def test_shared_model_image_reference_and_pull_policy(self):
        base = dict(BASE, modelCache={"enabled": True})
        for image, expected_ref, expected_policy in [
            ({"tag": "nightly"}, "pspdfkit/document-engine:nightly", "Always"),
            ({"tag": "nightly", "pullPolicy": "Never"}, "pspdfkit/document-engine:nightly", "Never"),
            ({"tag": "sha256:" + "a" * 64}, "pspdfkit/document-engine@sha256:" + "a" * 64, "IfNotPresent")]:
            docs = self.documents(dict(base, image=image))
            prep = self.preparation(docs)["spec"]["template"]["spec"]["containers"][0]
            pod = next(d for d in docs if d["kind"] == "Deployment")["spec"]["template"]["spec"]
            for container in [prep, pod["containers"][0], pod["initContainers"][0]]:
                self.assertEqual(container["image"], expected_ref)
                self.assertEqual(container["imagePullPolicy"], expected_policy)
        self.assertEqual(self.workload({})["template"]["spec"]["containers"][0]["imagePullPolicy"], "IfNotPresent")

    def test_model_preparation_network_policy(self):
        values = dict(BASE, modelCache={"enabled": True}, networkPolicy={"allowExternalEgress": False,
            "extraEgress": [{"to": [{"ipBlock": {"cidr": "192.0.2.0/24"}}], "ports": [{"port": 443, "protocol": "TCP"}]}]})
        docs = self.documents(values)
        job = self.preparation(docs)
        policies = [d for d in docs if d["kind"] == "NetworkPolicy"]
        prep = next(d for d in policies if d["metadata"]["name"] == job["metadata"]["name"])
        main = next(d for d in policies if d is not prep)
        self.assertEqual(prep["spec"]["ingress"], [])
        self.assertEqual(prep["spec"]["egress"], main["spec"]["egress"])
        self.assertNotIn({}, prep["spec"]["egress"])
        self.assertEqual(prep["spec"]["podSelector"]["matchLabels"], job["spec"]["template"]["metadata"]["labels"])
        self.assertNotIn("app.kubernetes.io/name", prep["spec"]["podSelector"]["matchLabels"])
        self.assertEqual(prep["metadata"]["annotations"]["helm.sh/hook"], "pre-install,pre-upgrade")
        self.assertEqual(prep["metadata"]["annotations"]["helm.sh/hook-delete-policy"], "before-hook-creation")
        self.assertLess(int(prep["metadata"]["annotations"]["helm.sh/hook-weight"]),
                        int(job["metadata"]["annotations"]["helm.sh/hook-weight"]))
        self.assertFalse(any(d["kind"] == "NetworkPolicy" for d in self.documents(dict(values, networkPolicy={"enabled": False}))))

    def test_proxy_and_custom_trust(self):
        values = dict(BASE, config={"proxy": {"http": "http://proxy", "https": "https://proxy"}},
                      certificateTrust={"downloaderTrustFileName": "ca.pem", "customCertificates": [
                          {"name": "ca", "path": "ca.pem", "configMap": {"name": "trust", "key": "ca.pem"}}]},
                      extraEnvs=[{"name": "NO_PROXY", "value": "localhost"},
                                 {"name": "HTTPS_PROXY", "value": "http://override"},
                                 {"name": "SSL_CERT_FILE", "value": "/certificate-stores-custom/ca.pem"}],
                      modelCache={"enabled": True})
        pod = self.preparation(self.documents(values))["spec"]["template"]["spec"]
        env = {entry["name"]: entry.get("value") for entry in pod["containers"][0]["env"]}
        self.assertEqual(env["HTTP_PROXY"], "http://proxy")
        self.assertEqual(env["HTTPS_PROXY"], "http://override")
        self.assertEqual(env["NO_PROXY"], "localhost")
        self.assertEqual(env["SSL_CERT_FILE"], "/certificate-stores-custom/ca.pem")
        self.assertEqual(env["DOWNLOADER_CERT_FILE_PATH"], "/certificate-stores-custom/ca.pem")
        self.assertIn({"name": "custom-trust-ca", "configMap": {"name": "trust", "items": [{"key": "ca.pem", "path": "ca.pem"}]}}, pod["volumes"])

    def test_external_env_from_preparation_precedence(self):
        refs = [{"configMapRef": {"name": "external-config"}},
                {"secretRef": {"name": "external-credentials"}, "prefix": "CUSTOM_"}]
        values = dict(BASE, config={"proxy": {"http": "http://chart-proxy", "https": "https://chart-proxy"}},
                      certificateTrust={"downloaderTrustFileName": "ca.pem"},
                      extraEnvFrom=refs,
                      extraEnvs=[{"name": "HTTPS_PROXY", "value": "http://explicit-override"}],
                      modelCache={"enabled": True})
        docs = self.documents(values)
        job = self.preparation(docs)
        prep = job["spec"]["template"]["spec"]["containers"][0]
        name = self.claim(docs)["metadata"]["name"] + "-config"
        hook_config = next(d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == name)
        self.assertEqual(hook_config["data"], {"HTTP_PROXY": "http://chart-proxy", "HTTPS_PROXY": "https://chart-proxy",
                                                "DOWNLOADER_CERT_FILE_PATH": "/certificate-stores-custom/ca.pem"})
        self.assertEqual(hook_config["metadata"]["annotations"]["helm.sh/hook"], "pre-install,pre-upgrade")
        self.assertEqual(hook_config["metadata"]["annotations"]["helm.sh/hook-delete-policy"], "before-hook-creation")
        self.assertLess(int(hook_config["metadata"]["annotations"]["helm.sh/hook-weight"]),
                        int(job["metadata"]["annotations"]["helm.sh/hook-weight"]))
        self.assertEqual(prep["envFrom"], [{"configMapRef": {"name": name}}] + refs)
        main = next(d for d in docs if d["kind"] == "Deployment")["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(main["envFrom"][-2:], refs)
        env = {entry["name"]: entry for entry in prep["env"]}
        self.assertNotIn("HTTP_PROXY", env)
        self.assertNotIn("DOWNLOADER_CERT_FILE_PATH", env)
        self.assertEqual(env["HTTPS_PROXY"]["value"], "http://explicit-override")
        self.assertEqual(env["ACTIVATION_KEY"]["valueFrom"]["secretKeyRef"], {"name": "de-license", "key": "key"})
        self.assertEqual(env["DATA_EXTRACTION_USE_CPU"]["value"], "true")
        self.assertEqual(env["MODELS_CACHE_PATH"]["value"], "/models-cache")
        self.assertEqual(env["MAESTRO_WARMUP_INCLUDE_CUDA_RUNTIME"]["value"], "0")
        no_chart_proxy = self.documents(dict(BASE, extraEnvFrom=refs, modelCache={"enabled": True}))
        plain_prep = self.preparation(no_chart_proxy)["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(plain_prep["envFrom"], refs)
        self.assertFalse(any(d["kind"] == "ConfigMap" and d["metadata"]["name"].endswith("-config") for d in no_chart_proxy))
        disabled = self.documents(dict(values, modelCache={"enabled": False}))
        self.assertFalse(any(d["kind"] == "Job" or (d["kind"] == "ConfigMap" and d["metadata"]["name"].endswith("-config")) for d in disabled))
        disabled_main = next(d for d in disabled if d["kind"] == "Deployment")["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(disabled_main["envFrom"][-2:], refs)

    def test_stateful_job_preserves_only_asset_claim(self):
        spec = self.workload(dict(STATEFUL, modelCache={"enabled": True}))
        self.assertEqual([c["metadata"]["name"] for c in spec["volumeClaimTemplates"]], ["data"])
        self.assertIn({"name": "models", "emptyDir": {"sizeLimit": "27Gi"}}, spec["template"]["spec"]["volumes"])

    def test_native_runtime_download_setting(self):
        values = dict(BASE, modelCache={"enabled": True},
                      extraEnvs=[{"name": "MODELS_ALLOW_DOWNLOAD", "value": "true"}])
        docs = self.documents(values)
        prep = self.preparation(docs)["spec"]["template"]["spec"]["containers"][0]
        main = next(d for d in docs if d["kind"] == "Deployment")["spec"]["template"]["spec"]["containers"][0]
        self.assertNotIn("MODELS_ALLOW_DOWNLOAD", {entry["name"] for entry in prep["env"]})
        self.assertEqual([entry for entry in main["env"] if entry["name"] == "MODELS_ALLOW_DOWNLOAD"],
                         [{"name": "MODELS_ALLOW_DOWNLOAD", "value": "true"}])

    def test_manual_native_preparation_options(self):
        volumes = [{"name": "private-cache", "emptyDir": {"sizeLimit": "15Gi"}}]
        mounts = [{"name": "private-cache", "mountPath": "/models-cache"}]
        custom_init = {"name": "prepare-models", "image": "pspdfkit/document-engine:1.22.0",
                       "args": ["/sbin/pspdfkit", "warmup"], "volumeMounts": mounts}
        for workload in ("Deployment", "StatefulSet"):
            for options in ({"initContainers": [custom_init]},
                            {"extraEnvs": [{"name": "MODELS_WARMUP_ON_STARTUP", "value": "true"}]},
                            {"extraEnvs": [{"name": "MODELS_ALLOW_DOWNLOAD", "value": "true"}]}):
                values = dict(BASE, workloadType=workload, nodeSelector={},
                              modelCache={"enabled": False}, extraVolumes=volumes,
                              extraVolumeMounts=mounts, **options)
                docs = self.documents(values)
                self.assertFalse(any(d["kind"] == "Job" for d in docs))
                pod = next(d["spec"]["template"]["spec"] for d in docs if d["kind"] == workload)
                self.assertIn(volumes[0], pod["volumes"])
                self.assertIn(mounts[0], pod["containers"][0]["volumeMounts"])
                if "initContainers" in options:
                    self.assertEqual(pod["initContainers"], [custom_init])
                else:
                    self.assertNotIn("initContainers", pod)
                    self.assertIn(options["extraEnvs"][0], pod["containers"][0]["env"])

    def test_model_cache_uses_chart_default_image(self):
        chart = yaml.safe_load((CHART / "Chart.yaml").read_text())
        tag = (chart.get("annotations") or {}).get("nutrient.io/image-tag") or chart["appVersion"]
        separator = "@" if tag.startswith("sha256:") else ":"
        expected_image = "pspdfkit/document-engine" + separator + tag
        docs = self.documents(dict(BASE, image={"tag": ""}, modelCache={"enabled": True}))
        prep = self.preparation(docs)["spec"]["template"]["spec"]["containers"][0]
        pod = next(d for d in docs if d["kind"] == "Deployment")["spec"]["template"]["spec"]
        for container in (prep, pod["initContainers"][0], pod["containers"][0]):
            self.assertEqual(container["image"], expected_image)

    def test_unsafe_configuration(self):
        for change in (dict(documentEngineLicense={}),
                       dict(modelCache={"enabled": True, "profile": "gpu"}),
                       dict(extraEnvs=[{"name": "MODELS_CACHE_PATH", "value": "/other"}]),
                       dict(extraEnvs=[{"name": "MODELS_WARMUP_ON_STARTUP", "value": "true"}]),
                       dict(extraEnvs=[{"name": "MODELS_PATH", "value": "/external-models/custom-source"}]),
                       dict(extraVolumes=[{"name": "models", "emptyDir": {}}])):
            values = dict(BASE, modelCache={"enabled": True})
            values.update(change)
            self.assertNotEqual(render(values).returncode, 0)

    def test_manual_prepared_source_with_existing_chart_settings(self):
        volumes = [{"name": "prepared-models", "persistentVolumeClaim": {
            "claimName": "shared", "readOnly": True}},
            {"name": "models", "emptyDir": {"sizeLimit": "15Gi"}}]
        mounts = [{"name": "prepared-models", "mountPath": "/external-models", "readOnly": True},
                  {"name": "models", "mountPath": "/models-cache"}]
        env = [{"name": "DATA_EXTRACTION_USE_CPU", "value": "true"},
               {"name": "MODELS_PATH", "value": "/external-models/custom-source"},
               {"name": "MODELS_ALLOW_DOWNLOAD", "value": "false"},
               {"name": "MODELS_WARMUP_ON_STARTUP", "value": "false"}]
        for values in (BASE, STATEFUL):
            docs = self.documents(dict(values, modelCache={"enabled": False},
                                       extraVolumes=volumes, extraVolumeMounts=mounts, extraEnvs=env))
            self.assertFalse(any(d["kind"] in ("Job", "PersistentVolumeClaim") for d in docs))
            pod = next(d["spec"]["template"]["spec"] for d in docs if d["kind"] in ("Deployment", "StatefulSet"))
            self.assertNotIn("initContainers", pod)
            for volume in volumes:
                self.assertIn(volume, pod["volumes"])
            main = pod["containers"][0]
            for entry in env:
                self.assertIn(entry, main["env"])
            for mount in mounts:
                self.assertIn(mount, main["volumeMounts"])
            self.assertNotIn({"name": "MODELS_PATH", "value": "/prepared-models/Nutrient/NativeSDK"}, main["env"])
