#!/usr/bin/env bash
set -euo pipefail
shopt -s nullglob

base=$(git rev-parse --verify "${1:?pass the pull request base commit}^{commit}")
base_ref="refs/remotes/origin/lint-test-$$"
lock=charts/ai-assistant/Chart.lock
if [[ -e "$lock" || -L "$lock" ]]; then
  echo "Remove or move $lock before running the static check" >&2
  exit 1
fi
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"; rm -f "$lock"; git update-ref -d "$base_ref"' EXIT
mkdir "$scratch/schemas"

kubernetes=v1.35.0
builtin_schemas='https://raw.githubusercontent.com/yannh/kubernetes-json-schema/d1c4696e4196b30341bd6831f1eaead0585ce936/{{.NormalizedKubernetesVersion}}-standalone-strict/{{.ResourceKind}}{{.KindSuffix}}.json'
custom_schemas='https://raw.githubusercontent.com/datreeio/CRDs-catalog/3b743852b824013b4c6f16fbe7668882adb3e9af/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json'

excluded_chart=signing-service-example

echo 'Fetch the locked AI Assistant dependency'
# Keep the pin in CI so it does not change chart release packaging.
cp .github/chart-locks/ai-assistant.Chart.lock "$lock"
helm repo add nutrient https://pspdfkit.github.io/helm-charts --force-update
helm dependency build charts/ai-assistant --skip-refresh

# CT expects a remote-tracking ref. Point it at the exact base of the PR merge tree.
git update-ref "$base_ref" "$base"
ct lint --target-branch "${base_ref##*/}" --excluded-charts "$excluded_chart" \
  --skip-helm-dependencies --validate-maintainers=false \
  --helm-lint-extra-args "--strict --kube-version $kubernetes"

validate() {
  local chart=$1 profile=$2
  shift 2
  echo "Validate $chart ($profile)"
  helm lint "$chart" --strict --kube-version "$kubernetes" "$@"
  helm template lint "$chart" --kube-version "$kubernetes" --include-crds "$@" > "$scratch/manifest.yaml"
  kubeconform -strict -summary -kubernetes-version "${kubernetes#v}" -cache "$scratch/schemas" \
    -schema-location "$builtin_schemas" -schema-location "$custom_schemas" "$scratch/manifest.yaml"
}

for metadata in charts/*/Chart.yaml; do
  chart=${metadata%/Chart.yaml}
  [[ ${chart##*/} == "$excluded_chart" ]] && continue
  if [[ -f "$chart/.schema.yaml" ]]; then
    (cd "$chart" && helm schema --output "$scratch/values.schema.json")
    diff -u "$chart/values.schema.json" "$scratch/values.schema.json"
  fi
  validate "$chart" defaults
  for values in "$chart"/ci/*-values.yaml "$chart"/values.example-*.yaml ".github/ci-values/${chart##*/}/"*.yaml; do
    validate "$chart" "${values##*/}" -f "$values"
  done
done
