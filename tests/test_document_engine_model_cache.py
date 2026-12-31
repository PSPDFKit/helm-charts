"""Render the opt-in per-replica Data Extraction cache."""
from pathlib import Path
import subprocess
import unittest

import yaml

CHART = Path(__file__).resolve().parents[1] / "charts" / "document-engine"
BASE = dict(workloadType="StatefulSet", image={"tag": "1.22.0"},
            documentEngineLicense={"externalSecret": {"name": "de-license", "key": "key"}})


def render(values):
    return subprocess.run(["helm", "template", "qa", str(CHART), "-f", "-"],
                          input=yaml.safe_dump(values), capture_output=True, text=True)


class ModelCache(unittest.TestCase):
    def workload(self, values):
        result = render(values)
        self.assertEqual(result.returncode, 0, result.stderr)
        return next(d["spec"] for d in yaml.safe_load_all(result.stdout)
                    if d and d["kind"] in ("Deployment", "StatefulSet"))

    def test_disabled(self):
        for values in ({}, BASE):
            self.assertNotIn("/models-cache", str(self.workload(values)))

    def test_init(self):
        spec = self.workload(dict(BASE, replicaCount=2, modelCache={"enabled": True},
                                  initContainers=[{"name": "custom", "image": "test"}]))
        self.assertEqual([c["metadata"]["name"] for c in spec["volumeClaimTemplates"]],
                         ["data", "models"])
        pod = spec["template"]["spec"]
        custom, init = pod["initContainers"]
        self.assertEqual(custom["name"], "custom")
        main = pod["containers"][0]
        self.assertEqual(init["image"], main["image"])
        self.assertEqual(init["args"], ["/sbin/pspdfkit", "warmup"])
        self.assertEqual(init["env"][0]["valueFrom"]["secretKeyRef"],
                         {"name": "de-license", "key": "key"})
        self.assertTrue(main["volumeMounts"][0]["readOnly"])
        self.assertFalse(init["volumeMounts"][0].get("readOnly", False))

    def test_gpu(self):
        resources = {"limits": {"nvidia.com/gpu": 1}}
        spec = self.workload(dict(BASE, resources=resources,
                                  modelCache={"enabled": True, "profile": "gpu"}))
        pod = spec["template"]["spec"]
        for container in (pod["initContainers"][0], pod["containers"][0]):
            self.assertEqual(container["resources"], resources)
            self.assertIn({"name": "DATA_EXTRACTION_USE_CPU", "value": "false"}, container["env"])

    def test_serving(self):
        for mode, download, readonly in [("startup", False, False), ("none", False, True),
                                         ("none", True, False)]:
            cache = dict(enabled=True, warmup=mode, allowDownload=download)
            pod = self.workload(dict(BASE, modelCache=cache))["template"]["spec"]
            self.assertNotIn("initContainers", pod)
            main = pod["containers"][0]
            self.assertEqual(main["volumeMounts"][0]["readOnly"], readonly)
            self.assertIn({"name": "MODELS_WARMUP_ON_STARTUP",
                           "value": str(mode == "startup").lower()}, main["env"])

    def test_unsafe_configuration(self):
        for change in (dict(workloadType="Deployment"), dict(image={"tag": ""}),
                       dict(documentEngineLicense={}),
                       dict(modelCache={"enabled": True, "profile": "gpu"})):
            values = dict(BASE, modelCache={"enabled": True})
            values.update(change)
            self.assertNotEqual(render(values).returncode, 0)

    def test_prepared_source(self):
        cache = dict(enabled=True, sourceClaim="shared")
        pod = self.workload(dict(BASE, modelCache=cache))["template"]["spec"]
        self.assertIn({"name": "prepared-models", "persistentVolumeClaim": {
            "claimName": "shared", "readOnly": True}}, pod["volumes"])
        for container in (pod["initContainers"][0], pod["containers"][0]):
            self.assertIn({"name": "MODELS_PATH", "value": "/prepared-models/Nutrient/NativeSDK"},
                          container["env"])
            self.assertIn({"name": "prepared-models", "mountPath": "/prepared-models",
                           "readOnly": True}, container["volumeMounts"])
