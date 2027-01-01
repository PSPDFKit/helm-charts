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

Docker Hub serves the index, which has the platforms. ECR Public is only asked
for the tag's digest: it limits anonymous downloads, and CI runners share IP
addresses. The digest is the hash of the index, so the same digest means the
same index, with the same platforms.
"""

import argparse
import functools
import hashlib
import http.client
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.request

import yaml

ANNOTATION = "nutrient.io/image-tag"
DOCKER_HUB = "docker.io/pspdfkit/document-engine"
ECR_PUBLIC = "public.ecr.aws/pspdfkit/document-engine"
PLATFORMS = ("linux/amd64", "linux/arm64")
TAG = re.compile(r"(?P<version>\d+\.\d+\.\d+)-r\d{8}(?:\d{4})?")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
MANIFEST_TYPES = (
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
)


class Unavailable(Exception):
    pass


def retried(lookup, attempts=3, delay=10):
    """LOOKUP, called again when it raises Unavailable."""
    @functools.wraps(lookup)
    def wrapper(reference):
        for attempt in range(1, attempts):
            try:
                return lookup(reference)
            except Unavailable:
                time.sleep(delay * attempt)
        return lookup(reference)
    return wrapper


@retried
def inspect(reference):
    """The raw manifest of REFERENCE, as the registry serves it."""
    result = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", "--raw", reference],
        capture_output=True,
    )
    if result.returncode != 0:
        raise Unavailable(f"{reference}: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


@retried
def resolve(reference):
    """The digest REFERENCE names, from a HEAD request that downloads no manifest."""
    name, tag = reference.rsplit(":", 1)
    host, repository = name.split("/", 1)
    try:
        token_url = f"https://{host}/token/?service={host}&scope=repository:{repository}:pull"
        with urllib.request.urlopen(token_url, timeout=30) as response:
            token = json.load(response).get("token")
        request = urllib.request.Request(
            f"https://{host}/v2/{repository}/manifests/{tag}",
            method="HEAD",
            headers={"Authorization": f"Bearer {token}", "Accept": ", ".join(MANIFEST_TYPES)},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            digest = response.headers.get("Docker-Content-Digest") or ""
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise Unavailable(f"{reference}: {error}")
    if not DIGEST.fullmatch(digest):
        raise Unavailable(f"{reference}: the registry gave no digest.")
    return digest


def image_fields(chart_text):
    chart = yaml.safe_load(chart_text) or {}
    annotations = chart.get("annotations") or {}
    return annotations.get(ANNOTATION), chart.get("appVersion")


def check(chart_text, *, inspect=inspect, resolve=resolve, base_chart_text=None):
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

    reference = f"{DOCKER_HUB}:{tag}"
    raw = inspect(reference)
    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    try:
        manifests = json.loads(raw).get("manifests")
    except ValueError:
        manifests = None
    if not manifests:
        raise Unavailable(f"{reference} is not a multi-platform image index.")
    platforms = {f"{m.get('platform', {}).get('os')}/{m.get('platform', {}).get('architecture')}" for m in manifests}
    missing = [p for p in PLATFORMS if p not in platforms]
    if missing:
        raise Unavailable(f"{reference} has no {', '.join(missing)} image.")

    ecr_reference = f"{ECR_PUBLIC}:{tag}"
    ecr_digest = resolve(ecr_reference)
    if ecr_digest != digest:
        raise Unavailable(
            f"The registries have different images for the tag: {DOCKER_HUB} {digest}, {ECR_PUBLIC} {ecr_digest}"
        )
    return [
        f"{reference}: {digest}, {', '.join(PLATFORMS)}",
        f"{ecr_reference}: {ecr_digest}",
        f"{tag} is public, the same image in every registry.",
    ]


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
