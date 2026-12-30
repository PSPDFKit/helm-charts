#!/usr/bin/env bash
set -euo pipefail

image=$(helm template maestrod-smoke charts/maestrod --show-only templates/deployment.yaml |
  awk '$1 == "image:" { gsub(/"/, "", $2); print $2 }')
if [[ ! "$image" =~ ^pspdfkit/maestrod:([0-9]+\.[0-9]+\.[0-9]+)$ ]]; then
  echo 'Expected a Maestrod release tag in the chart default image' >&2
  exit 1
fi
version=${BASH_REMATCH[1]}

account=$(aws sts get-caller-identity --query Account --output text)
registry="$account.dkr.ecr.$AWS_REGION.amazonaws.com"

release=$(aws ecr batch-get-image --repository-name maestrod --image-ids "imageTag=$version")
slim=$(aws ecr batch-get-image --repository-name maestrod --image-ids "imageTag=$version-slim")

# An ECR access error must fail the step, not look like a missing image.
for response in "$release" "$slim"; do
  if ! jq -e '(.failures | length) == 0 and (.images | length) == 1' <<< "$response" > /dev/null; then
    jq -r '.failures[] | "\(.imageId.imageTag): \(.failureCode): \(.failureReason)"' <<< "$response" >&2
    exit 1
  fi
done

digest=$(jq -er '.images[0].imageId.imageDigest | select(test("^sha256:[a-f0-9]{64}$"))' <<< "$slim")
expected=$(jq -er '.images[0].imageManifest | fromjson | .annotations["com.nutrient.maestro.slim-index"]' <<< "$release")
if [[ "$digest" != "$expected" ]]; then
  echo "The $version-slim digest does not match the annotation on release $version" >&2
  exit 1
fi
jq -e '.images[0].imageManifest | fromjson |
  any(.manifests[]; .platform.os == "linux" and .platform.architecture == "amd64")' <<< "$slim" > /dev/null ||
  { echo "The $version-slim image does not include linux/amd64" >&2; exit 1; }

# The chart joins repository and tag with a colon. Kubernetes pulls by digest
# when the resulting image reference contains both a tag and a digest.
printf 'registry=%s\ntag=%s-slim@%s\n' "$registry" "$version" "$digest" >> "$GITHUB_OUTPUT"
echo "Verified Maestrod $version-slim ($digest)"
