"""Check that the image a chart's `nutrient.io/image-tag` annotation names is public.

Usage: python .github/scripts/image_available.py [CHART_DIR] [--base-chart FILE]
Requires PyYAML and Docker Buildx.

The Document Engine chart deploys the tag in its `nutrient.io/image-tag`
annotation instead of `appVersion` (the `document-engine.imageTag` helper).
A chart with the annotation must not merge before that image is public, or
installs fail to pull it. Without the annotation, the check passes.
With --base-chart, skip registry queries when the annotation and appVersion
are unchanged from the base Chart.yaml.

With the annotation, the tag must:
- have the form X.Y.Z-rYYYYMMDD or X.Y.Z-rYYYYMMDDHHMM, with X.Y.Z equal to
  the chart's appVersion;
- exist in every registry below, as an image index with linux/amd64 and
  linux/arm64;
- have the same index digest in every registry.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

import yaml

ANNOTATION = "nutrient.io/image-tag"
REPOSITORIES = (
    "docker.io/pspdfkit/document-engine",
    "public.ecr.aws/pspdfkit/document-engine",
)
PLATFORMS = ("linux/amd64", "linux/arm64")
TAG = re.compile(r"(?P<version>\d+\.\d+\.\d+)-r\d{8}(?:\d{4})?")


class Unavailable(Exception):
    pass


def inspect(reference, attempts=3, delay=10):
    """The raw manifest of REFERENCE, as the registry serves it."""
    for attempt in range(1, attempts + 1):
        result = subprocess.run(
            ["docker", "buildx", "imagetools", "inspect", "--raw", reference],
            capture_output=True,
        )
        if result.returncode == 0:
            return result.stdout
        error = result.stderr.decode(errors="replace").strip()
        if attempt < attempts:
            time.sleep(delay * attempt)
    raise Unavailable(f"{reference}: {error}")


def image_fields(chart_text):
    chart = yaml.safe_load(chart_text) or {}
    annotations = chart.get("annotations") or {}
    return annotations.get(ANNOTATION), chart.get("appVersion")


def check(chart_text, inspect=inspect, *, base_chart_text=None):
    """Return a list of lines that say what passed. Raise Unavailable on failure."""
    tag, app_version = image_fields(chart_text)
    if tag is None:
        return [f"No {ANNOTATION} annotation: the chart deploys appVersion. Nothing to check."]

    if base_chart_text is not None and (tag, app_version) == image_fields(base_chart_text):
        return [f"{ANNOTATION} and appVersion are unchanged. Skipping registry checks."]

    tag = str(tag)
    app_version = str(app_version)
    match = TAG.fullmatch(tag)
    if match is None:
        raise Unavailable(f"{ANNOTATION} is '{tag}', not X.Y.Z-rYYYYMMDD or X.Y.Z-rYYYYMMDDHHMM.")
    if match["version"] != app_version:
        raise Unavailable(f"{ANNOTATION} '{tag}' is a rebuild of {match['version']}, but appVersion is {app_version}.")

    lines = []
    digests = {}
    for repository in REPOSITORIES:
        reference = f"{repository}:{tag}"
        raw = inspect(reference)
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        try:
            manifests = json.loads(raw).get("manifests")
        except ValueError:
            manifests = None
        if not manifests:
            raise Unavailable(f"{reference} is not a multi-platform image index.")
        platforms = {
            f"{m.get('platform', {}).get('os')}/{m.get('platform', {}).get('architecture')}" for m in manifests
        }
        missing = [p for p in PLATFORMS if p not in platforms]
        if missing:
            raise Unavailable(f"{reference} has no {', '.join(missing)} image.")
        digests[repository] = digest
        lines.append(f"{reference}: {digest}, {', '.join(PLATFORMS)}")

    if len(set(digests.values())) != 1:
        raise Unavailable(
            "The registries have different images for the tag: "
            + ", ".join(f"{repository} {digest}" for repository, digest in digests.items())
        )
    lines.append(f"{tag} is public, the same image in every registry.")
    return lines


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("chart_dir", type=Path, nargs="?", default="charts/document-engine")
    parser.add_argument("--base-chart", type=Path, help="Chart.yaml from the pull request base")
    args = parser.parse_args(argv[1:])
    chart_path = args.chart_dir / "Chart.yaml"
    base_chart_text = args.base_chart.read_text() if args.base_chart else None
    try:
        lines = check(chart_path.read_text(), base_chart_text=base_chart_text)
    except Unavailable as error:
        print(f"::error file={chart_path}::{error}")
        print("A chart that names this image must not merge before the image is public. "
              "If the image is still being published, re-run this check later.")
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
