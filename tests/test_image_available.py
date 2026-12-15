"""Run with: python -m unittest discover -s tests -v (requires PyYAML).

The image gate for a chart's `nutrient.io/image-tag` annotation, with the
registries replaced by a fake. No network access. The charts are fixtures,
not the repository's Chart.yaml, so a rebuild chart on a branch does not
change what the tests check.
"""

import hashlib
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("image_available", ROOT / ".github/scripts/image_available.py")
image_available = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(image_available)

TAG = "1.21.0-r20261209"


def chart(app_version="1.21.0", annotations=None):
    text = f'apiVersion: v2\nname: document-engine\nversion: 8.11.1\nappVersion: "{app_version}"\n'
    if annotations:
        text += "annotations:\n" + "".join(f'  {key}: "{value}"\n' for key, value in annotations.items())
    return text


CHART = chart()


def rebuild_chart(tag=TAG, app_version="1.21.0"):
    return chart(app_version, {"nutrient.io/image-tag": tag})


def index(*platforms):
    return json.dumps({
        "schemaVersion": 2,
        "mediaType": "application/vnd.docker.distribution.manifest.list.v2+json",
        "manifests": [
            {"digest": f"sha256:{i}", "platform": dict(zip(("os", "architecture"), p.split("/")))}
            for i, p in enumerate(platforms)
        ],
    }).encode()


class Registries:
    """What each repository serves, by tag. A missing entry is not found."""

    def __init__(self, **by_repository):
        self.by_repository = by_repository
        self.asked = []

    def __call__(self, reference):
        self.asked.append(reference)
        repository, tag = reference.rsplit(":", 1)
        raw = self.by_repository.get(repository.split("/")[0], {}).get(tag)
        if raw is None:
            raise image_available.Unavailable(f"{reference}: not found")
        return raw


PUBLIC = index("linux/amd64", "linux/arm64")


def both(raw=PUBLIC, tag=TAG):
    return Registries(**{"docker.io": {tag: raw}, "public.ecr.aws": {tag: raw}})


class ImageAvailableTest(unittest.TestCase):
    def check(self, text, registries):
        return image_available.check(text, inspect=registries)

    def assertFails(self, text, registries, message):
        with self.assertRaisesRegex(image_available.Unavailable, message):
            self.check(text, registries)

    def test_chart_without_annotation_passes_without_asking_a_registry(self):
        for text in (CHART, chart(annotations={"artifacthub.io/license": "BSD-3-Clause"})):
            with self.subTest(text=text):
                registries = Registries()
                lines = self.check(text, registries)
                self.assertEqual(registries.asked, [])
                self.assertIn("No nutrient.io/image-tag annotation", lines[0])

    def test_unrelated_chart_changes_skip_registry_queries(self):
        registries = Registries()
        updated = rebuild_chart().replace("8.11.1", "8.11.2") + '  artifacthub.io/license: "BSD-3-Clause"\n'
        image_available.check(updated, inspect=registries, base_chart_text=rebuild_chart())
        self.assertEqual(registries.asked, [])

    def test_added_or_changed_tag_queries_both_registries(self):
        for base in (CHART, rebuild_chart(tag="1.21.0-r20261208")):
            with self.subTest(base=base):
                registries = both()
                image_available.check(rebuild_chart(), inspect=registries, base_chart_text=base)
                self.assertEqual(registries.asked, [
                    f"docker.io/pspdfkit/document-engine:{TAG}",
                    f"public.ecr.aws/pspdfkit/document-engine:{TAG}",
                ])

    def test_app_version_change_alone_rejects_stale_tag(self):
        with self.assertRaisesRegex(image_available.Unavailable, "but appVersion is 1.22.0"):
            image_available.check(rebuild_chart(app_version="1.22.0"), inspect=Registries(),
                                  base_chart_text=rebuild_chart())

    def test_public_tag_passes(self):
        registries = both()
        lines = self.check(rebuild_chart(), registries)
        self.assertEqual(registries.asked, [
            f"docker.io/pspdfkit/document-engine:{TAG}",
            f"public.ecr.aws/pspdfkit/document-engine:{TAG}",
        ])
        digest = "sha256:" + hashlib.sha256(PUBLIC).hexdigest()
        self.assertIn(f"docker.io/pspdfkit/document-engine:{TAG}: {digest}, linux/amd64, linux/arm64", lines)
        self.assertEqual(lines[-1], f"{TAG} is public, the same image in every registry.")

    def test_rebuild_tag_with_time_passes(self):
        self.check(rebuild_chart(tag="1.21.0-r202612090315"), both(tag="1.21.0-r202612090315"))

    def test_tag_not_public_fails(self):
        self.assertFails(rebuild_chart(), Registries(), "docker.io/pspdfkit/document-engine:1.21.0-r20261209: not found")

    def test_tag_on_one_registry_only_fails(self):
        registries = Registries(**{"docker.io": {TAG: PUBLIC}})
        self.assertFails(rebuild_chart(), registries, "public.ecr.aws/pspdfkit/document-engine:1.21.0-r20261209: not found")

    def test_missing_platform_fails(self):
        self.assertFails(rebuild_chart(), both(index("linux/amd64")), "has no linux/arm64 image")

    def test_single_platform_manifest_fails(self):
        single = json.dumps({"schemaVersion": 2, "config": {}, "layers": []}).encode()
        self.assertFails(rebuild_chart(), both(single), "is not a multi-platform image index")

    def test_different_digests_fail(self):
        registries = Registries(**{"docker.io": {TAG: PUBLIC},
                                   "public.ecr.aws": {TAG: index("linux/arm64", "linux/amd64")}})
        self.assertFails(rebuild_chart(), registries, "The registries have different images for the tag")

    def test_rebuild_of_another_release_fails(self):
        self.assertFails(rebuild_chart(app_version="1.22.0"), both(),
                         "is a rebuild of 1.21.0, but appVersion is 1.22.0")

    def test_tag_that_is_not_a_rebuild_fails(self):
        for tag in ("1.21.0", "latest", "1.21.0-r2026120", "nightly"):
            with self.subTest(tag=tag):
                self.assertFails(rebuild_chart(tag=tag), both(tag=tag), "not X.Y.Z-rYYYYMMDD")

    def test_main_reports_a_failure_as_an_error_annotation(self):
        import contextlib
        import io
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "Chart.yaml").write_text(rebuild_chart(tag="latest"))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                status = image_available.main(["image_available.py", directory])
        self.assertEqual(status, 1)
        self.assertTrue(output.getvalue().startswith(f"::error file={directory}/Chart.yaml::"))


if __name__ == "__main__":
    unittest.main()
