{{/*
Expand the name of the chart.
*/}}
{{- define "document-engine.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
We truncate at 63 chars because some Kubernetes name fields are limited to this (by the DNS naming spec).
If release name contains chart name it will be used as a full name.
*/}}
{{- define "document-engine.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Create chart name and version as used by the chart label.
*/}}
{{- define "document-engine.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Document Engine image tag: image.tag if set, else the nutrient.io/image-tag
annotation in Chart.yaml, else the chart appVersion.
*/}}
{{- define "document-engine.imageTag" -}}
{{- .Values.image.tag | default (index (.Chart.Annotations | default dict) "nutrient.io/image-tag") | default .Chart.AppVersion -}}
{{- end }}

{{/*
Common labels
*/}}
{{- define "document-engine.labels" -}}
helm.sh/chart: {{ include "document-engine.chart" . }}
{{ include "document-engine.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Selector labels
*/}}
{{- define "document-engine.selectorLabels" -}}
app.kubernetes.io/name: {{ include "document-engine.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "document-engine.expirationSelectorLabels" -}}
document-engine.something/job: cleanup
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "document-engine.migrationSelectorLabels" -}}
document-engine.something/job: migration
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
Create the name of the service account to use
*/}}
{{- define "document-engine.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "document-engine.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}

{{- define "document-engine.database.migrationServiceAccountName" -}}
  {{- .Values.database.migrationJob.serviceAccountName | default (include "document-engine.serviceAccountName" .) -}}
{{- end -}}

{{- define "document-engine.database.migrationPodLabels" -}}
  {{- $labels := deepCopy (.root.Values.database.migrationJob.podLabels | default dict) -}}
  {{- if and (eq .mode "inherit") (eq .root.Values.database.postgres.auth "azure") -}}
    {{- $key := "azure.workload.identity/use" -}}
    {{- $runtime := mergeOverwrite (dict) (.root.Values.podLabels | default dict) (.root.Values.deploymentExtraSelectorLabels | default dict) -}}
    {{- $value := get $runtime $key -}}
    {{- if and (hasKey $labels $key) (ne (toString (get $labels $key)) (toString $value)) -}}
      {{- fail "database.migrationJob.podLabels azure.workload.identity/use must match the runtime label with inherited migration credentials" -}}
    {{- end -}}
    {{- if hasKey $runtime $key -}}
      {{- $_ := set $labels $key $value -}}
    {{- end -}}
  {{- end -}}
  {{- if $labels -}}
    {{- toYaml $labels -}}
  {{- end -}}
{{- end -}}

{{/*
License secret name
*/}}
{{- define "document-engine.license.secret.name" -}}
  {{- if not .Values.documentEngineLicense.externalSecret.name -}}
    {{- printf "%s-license" (include "document-engine.fullname" .) -}}
  {{- else -}}
    {{- .Values.documentEngineLicense.externalSecret.name -}}
  {{- end -}}
{{- end -}}

{{- define "document-engine.license.secret.key" -}}
  {{- if not .Values.documentEngineLicense.externalSecret.name -}}
    ACTIVATION_KEY
  {{- else -}}
    {{- .Values.documentEngineLicense.externalSecret.key -}}
  {{- end -}}
{{- end -}}

{{- define "document-engine.license.available" -}}
  {{- if or .Values.documentEngineLicense.activationKey 
            .Values.documentEngineLicense.externalSecret.name -}}
    {{- true -}}
  {{- else -}}
    {{- false -}}
  {{- end -}}
{{- end -}}

{{/*
Clustering and networking
*/}}
{{- define "document-engine.clustering.service.enabled" -}}
  {{- if and .Values.clustering.enabled
             (eq .Values.clustering.method "kubernetes_dns") -}}
    {{- true -}}
  {{- else -}}
    {{- false -}}
  {{- end -}}
{{- end }}

{{- define "document-engine.clustering.service.name" -}}
  {{- include "document-engine.fullname" . }}-cl
{{- end }}

{{- define "document-engine.envoySidecar.enabled" -}}
  {{- if and .Values.envoySidecar.enabled
             (or .Values.autoscaling.enabled
                 (and .Values.replicaCount 
                      (gt (.Values.replicaCount | int) 1))) -}}
    {{- true -}}
  {{- else -}}
    {{- false -}}
  {{- end -}}
{{- end }}

{{/*
Database parameters
*/}}
{{- define "document-engine.storage.postgres.enabled" -}}
  {{- if and .Values.database.enabled 
             (eq .Values.database.engine "postgres") -}}
    {{- true -}}
  {{- else -}}
    {{- false -}}
  {{- end -}}
{{- end -}}

{{- define "document-engine.storage.redis.secret.name" -}}
  {{- if not .Values.assetStorage.redis.externalSecretName -}}
    {{- printf "%s-redis" (include "document-engine.fullname" .) -}}
  {{- else -}}
    {{- .Values.assetStorage.redis.externalSecretName -}}
  {{- end -}}
{{- end -}}

{{/*
Object storage parameters
*/}}
{{- define "document-engine.storage.s3.enabled" -}}
  {{- if or (eq .Values.assetStorage.backendType "s3")
            (and .Values.assetStorage.backendFallback.enabled
                 .Values.assetStorage.backendFallback.enabledS3 ) -}}
    {{- true -}}
  {{- else -}}
    {{- false -}}
  {{- end -}}
{{- end -}}

{{- define "document-engine.storage.s3.createSecret" -}}
  {{- if and (eq (include "document-engine.storage.s3.enabled" .) "true") 
             (not .Values.assetStorage.s3.externalSecretName) -}}
    {{- true -}}
  {{- else -}}
    {{- false -}}
  {{- end -}}
{{- end -}}

{{- define "document-engine.storage.s3.secret.name" -}}
  {{- if (eq (include "document-engine.storage.s3.createSecret" .) "true") -}}
    {{- printf "%s-s3" (include "document-engine.fullname" .) -}}
  {{- else -}}
    {{- .Values.assetStorage.s3.externalSecretName -}}
  {{- end -}}
{{- end -}}

{{/*
Whether Document Engine signs in to PostgreSQL with a token. An unset
database.postgres.auth, as `helm upgrade --reuse-values` from an older chart
leaves it, means password.
*/}}
{{- define "document-engine.database.tokenAuth" -}}
  {{- if has .Values.database.postgres.auth (list "azure" "aws") -}}
    {{- true -}}
  {{- else -}}
    {{- false -}}
  {{- end -}}
{{- end -}}

{{/* Require Secret keys without overriding later envFrom sources. The entrypoint discards these checks. */}}
{{- define "document-engine.database.inheritedKeyChecks" -}}
  {{- $secret := .Values.database.postgres.externalSecretName -}}
  {{- $keys := list "PGUSER" -}}
  {{- if eq (include "document-engine.database.tokenAuth" .) "false" -}}
    {{- $keys = append $keys "PGPASSWORD" -}}
  {{- end -}}
  {{- range $keys }}
- name: DE_CHECK_{{ . }}
  valueFrom:
    secretKeyRef:
      name: {{ $secret | quote }}
      key: {{ . }}
  {{- end -}}
{{- end -}}

{{- define "document-engine.database.migrationCredentials" -}}
  {{- $job := .Values.database.migrationJob -}}
  {{- $mode := $job.credentials -}}
  {{- $enabled := and .Values.database.enabled $job.enabled -}}
  {{- if and (ne $mode nil) (not $enabled) -}}
    {{- fail "database.migrationJob.credentials requires an enabled database and migration job" -}}
  {{- end -}}
  {{- if eq $mode nil -}}
    {{- if and $enabled (eq (include "document-engine.database.tokenAuth" .) "true") -}}
      {{- $mode = "inherit" -}}
    {{- else -}}
      {{- $mode = "legacy" -}}
    {{- end -}}
  {{- else if not (has $mode (list "inherit" "separate")) -}}
    {{- fail "database.migrationJob.credentials must be inherit or separate" -}}
  {{- end -}}
  {{- if and $job.serviceAccountName (ne $mode "separate") -}}
    {{- fail "database.migrationJob.serviceAccountName requires separate migration credentials" -}}
  {{- end -}}
  {{- if eq $mode "inherit" -}}
    {{- if .Values.database.postgres.externalAdminSecretName -}}
      {{- fail "database.postgres.externalAdminSecretName is not allowed with inherited migration credentials" -}}
    {{- end -}}
  {{- else if eq $mode "separate" -}}
    {{- include "document-engine.database.validateSeparateCredentials" . -}}
  {{- end -}}
  {{- if ne $mode "legacy" -}}
    {{- $version := regexFind "^v?[0-9]+[.][0-9]+[.][0-9]+" (.Values.image.tag | default "" | toString) -}}
    {{- if and $version (semverCompare "<1.22.0" $version) -}}
      {{- fail "database migration credentials require Document Engine 1.22.0 or later; update image.tag" -}}
    {{- end -}}
    {{- $reserved := list "DE_CHECK_PGUSER" "DE_CHECK_PGPASSWORD" "PG_ADMIN_USER" "PG_ADMIN_PASSWORD" "PG_MIGRATION_CREDENTIALS" "PG_RUNTIME_USER" "PGAUTH" -}}
    {{- if or (eq $mode "separate") (eq (include "document-engine.database.tokenAuth" .) "true") -}}
      {{- $reserved = append $reserved "PGPASSWORD" -}}
    {{- end -}}
    {{- if eq $mode "separate" -}}
      {{- if eq .Values.database.postgres.auth "aws" -}}
        {{- $reserved = concat $reserved (list "PG_AWS_ACCESS_KEY_ID" "PG_AWS_SECRET_ACCESS_KEY" "PG_AWS_ROLE_ARN" "PG_AWS_EXTERNAL_ID"
              "AWS_ACCESS_KEY_ID" "AWS_SECRET_ACCESS_KEY" "AWS_SESSION_TOKEN" "AWS_ROLE_ARN" "AWS_WEB_IDENTITY_TOKEN_FILE"
              "AWS_CONTAINER_CREDENTIALS_FULL_URI" "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI") -}}
      {{- else if eq .Values.database.postgres.auth "azure" -}}
        {{- $reserved = concat $reserved (list "PG_AZURE_CLIENT_ID" "PG_AZURE_CLIENT_SECRET" "PG_AZURE_TENANT_ID" "PG_AZURE_CLIENT_CERTIFICATE_PATH"
              "AZURE_CLIENT_ID" "AZURE_CLIENT_SECRET" "AZURE_CLIENT_CERTIFICATE_PATH" "AZURE_TENANT_ID" "AZURE_FEDERATED_TOKEN_FILE"
              "IDENTITY_ENDPOINT" "IDENTITY_HEADER" "IDENTITY_SERVER_THUMBPRINT" "IMDS_ENDPOINT" "MSI_ENDPOINT") -}}
      {{- end -}}
    {{- end -}}
    {{- range .Values.extraEnvs -}}
      {{- if has .name $reserved -}}
        {{- fail (printf "extraEnvs may not set %s with %s migration credentials" .name $mode) -}}
      {{- end -}}
    {{- end -}}
  {{- end -}}
  {{- $mode -}}
{{- end -}}

{{- define "document-engine.database.runtimeSecretName" -}}
  {{- .Values.database.postgres.externalSecretName | default (printf "%s-db-runtime" (include "document-engine.fullname" .)) -}}
{{- end -}}

{{- define "document-engine.database.adminSecretName" -}}
  {{- .Values.database.postgres.externalAdminSecretName | default (printf "%s-db-admin" (include "document-engine.fullname" .)) -}}
{{- end -}}

{{- define "document-engine.database.runtimeSecretData" -}}
PGUSER: {{ .Values.database.postgres.username | b64enc | quote }}
{{- if eq (include "document-engine.database.tokenAuth" .) "false" }}
PGPASSWORD: {{ .Values.database.postgres.password | b64enc | quote }}
{{- end }}
{{- end -}}

{{- define "document-engine.database.validateSeparateCredentials" -}}
  {{- $postgres := .Values.database.postgres -}}
  {{- $runtime := include "document-engine.database.runtimeSecretName" . -}}
  {{- $admin := include "document-engine.database.adminSecretName" . -}}
  {{- $jobAccount := .Values.database.migrationJob.serviceAccountName | default "" -}}
  {{- $tokenAuth := eq (include "document-engine.database.tokenAuth" .) "true" -}}
  {{- if and $tokenAuth (not $jobAccount) -}}
    {{- fail "database.migrationJob.serviceAccountName is required for separate migration credentials with token authentication" -}}
  {{- end -}}
  {{- if and $jobAccount (eq $jobAccount (include "document-engine.serviceAccountName" .)) -}}
    {{- fail "database.migrationJob.serviceAccountName must be distinct from the runtime service account" -}}
  {{- end -}}
  {{- $common := include "document-engine.fullname" . -}}
  {{- if or (eq $admin $runtime) (eq $admin $common) (eq $runtime $common) -}}
    {{- fail "separate migration credentials require distinct runtime, admin, and common Secret names" -}}
  {{- end -}}
  {{- if not $postgres.externalAdminSecretName -}}
    {{- if or (eq $postgres.adminUsername "postgres") (and (not $tokenAuth) (eq $postgres.adminPassword "despair")) -}}
      {{- fail "separate migration credentials cannot use legacy admin defaults; set non-default credentials or externalAdminSecretName" -}}
    {{- end -}}
    {{- if not $postgres.adminUsername -}}
      {{- fail "database.postgres.adminUsername must be specified for generated separate migration credentials" -}}
    {{- end -}}
    {{- if and (not $tokenAuth) (not $postgres.adminPassword) -}}
      {{- fail "database.postgres.adminPassword must be specified for generated separate migration credentials with password authentication" -}}
    {{- end -}}
  {{- end -}}
  {{- $names := list $runtime $admin -}}
  {{- $values := .Values -}}
  {{- range $provider, $source := $values.remoteSources }}
    {{- if has $source.externalSecretName $names -}}
      {{- fail (printf "remoteSources.%s must not reference a Secret reserved for separate migration credentials" $provider) -}}
    {{- end -}}
  {{- end -}}
  {{- if and (eq $postgres.auth "azure") (eq (include "document-engine.storage.azure.enabled" .) "true") -}}
    {{- with $values.assetStorage.azure -}}
      {{- if or .tenantId .clientId .clientSecret .clientCertificatePath -}}
        {{- fail "assetStorage.azure service principal settings override separate migration identities" -}}
      {{- end -}}
    {{- end -}}
  {{- end -}}
  {{- range $source, $name := dict
        "documentEngineLicense" $values.documentEngineLicense.externalSecret.name
        "apiAuth" $values.apiAuth.externalSecret.name
        "config.asyncJobEncryption" $values.config.asyncJobEncryption.externalSecret.name
        "dashboard.auth" $values.dashboard.auth.externalSecret.name -}}
    {{- if has $name $names -}}
      {{- fail (printf "%s must not reference a Secret reserved for separate migration credentials" $source) -}}
    {{- end -}}
  {{- end -}}
  {{- include "document-engine.database.rejectCredentialSecretRefs" (dict "value" (include "document-engine.storage.envFrom" (dict "root" .) | fromYamlArray) "names" $names "source" "assetStorage") -}}
  {{- range $source := list "extraEnvFrom" "extraEnvs" "extraVolumes" "initContainers" "sidecars" "certificateTrust" -}}
    {{- include "document-engine.database.rejectCredentialSecretRefs" (dict "value" (index $values $source) "names" $names "source" $source) -}}
  {{- end -}}
{{- end -}}

{{- define "document-engine.database.rejectCredentialSecretRefs" -}}
  {{- if kindIs "map" .value -}}
    {{- range $key, $value := .value -}}
      {{- $name := "" -}}
      {{- if and (kindIs "map" $value) (has $key (list "secretRef" "secretKeyRef" "secret")) -}}
        {{- $name = get $value "name" -}}
      {{- else if eq $key "secretName" -}}
        {{- $name = $value -}}
      {{- end -}}
      {{- if has $name $.names -}}
        {{- fail (printf "%s must not reference a Secret reserved for separate migration credentials" $.source) -}}
      {{- end -}}
      {{- include "document-engine.database.rejectCredentialSecretRefs" (dict "value" $value "names" $.names "source" $.source) -}}
    {{- end -}}
  {{- else if kindIs "slice" .value -}}
    {{- range .value -}}
      {{- include "document-engine.database.rejectCredentialSecretRefs" (dict "value" . "names" $.names "source" $.source) -}}
    {{- end -}}
  {{- end -}}
{{- end -}}

{{- define "document-engine.storage.envFrom" -}}
  {{- $methods := list "s3" "azure" "redis" -}}
  {{- if .legacyJob -}}
    {{- $methods = list "redis" "s3" "azure" -}}
  {{- end -}}
  {{- range $method := $methods -}}
    {{- $storage := index $.root.Values.assetStorage $method -}}
    {{- $enabled := $storage.enabled -}}
    {{- if ne $method "redis" -}}
      {{- $enabled = eq (include (printf "document-engine.storage.%s.enabled" $method) $.root) "true" -}}
    {{- end -}}
    {{- if and $enabled $storage.externalSecretName }}
- secretRef:
    name: {{ $storage.externalSecretName }}
    {{- end -}}
  {{- end -}}
{{- end -}}

{{- define "document-engine.storage.azure.enabled" -}}
  {{- if or (eq .Values.assetStorage.backendType "azure")
            (and .Values.assetStorage.backendFallback.enabled
                 .Values.assetStorage.backendFallback.enabledAzure ) -}}
    {{- true -}}
  {{- else -}}
    {{- false -}}
  {{- end -}}
{{- end -}}

{{- define "document-engine.storage.azure.createSecret" -}}
  {{- if and (eq (include "document-engine.storage.azure.enabled" .) "true") 
             (not .Values.assetStorage.azure.externalSecretName) -}}
    {{- true -}}
  {{- else -}}
    {{- false -}}
  {{- end -}}
{{- end -}}

{{- define "document-engine.storage.azure.secret.name" -}}
  {{- if (eq (include "document-engine.storage.azure.createSecret" .) "true") -}}
    {{- printf "%s-azure" (include "document-engine.fullname" .) -}}
  {{- else -}}
    {{- .Values.assetStorage.azure.externalSecretName -}}
  {{- end -}}
{{- end -}}

{{/*
CloudNativePG
*/}}
{{- define "document-engine.storage.cloudNativePG.cluster.name" -}}
  {{- if .Values.cloudNativePG.clusterName -}}
    {{- tpl .Values.cloudNativePG.clusterName $ -}}
  {{- else -}}
    {{- .Release.Name }}-postgres
  {{- end -}}
{{- end -}}

{{- define "document-engine.storage.cloudNativePG.superuser-secret.name" -}}
{{- include "document-engine.storage.cloudNativePG.cluster.name" . }}-superuser
{{- end -}}

{{/*
Whether the workload type is StatefulSet
*/}}
{{- define "document-engine.isStatefulSet" -}}
  {{- if eq .Values.workloadType "StatefulSet" -}}
    {{- true -}}
  {{- end -}}
{{- end -}}

{{/*
Pod scheduling: nodeSelector, affinity, tolerations, priorityClassName, topologySpread, schedulerName
*/}}
{{- define "document-engine.scheduling" -}}
{{- with .Values.nodeSelector }}
nodeSelector:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- with .Values.affinity }}
affinity:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- with .Values.tolerations }}
tolerations:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- if .Values.priorityClassName }}
priorityClassName: {{ .Values.priorityClassName | quote }}
{{- end }}
{{- with .Values.topologySpreadConstraints }}
topologySpreadConstraints:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- if .Values.schedulerName }}
schedulerName: {{ .Values.schedulerName | quote }}
{{- end }}
{{- end -}}

{{/*
Custom certificate trust volume definitions
*/}}
{{- define "document-engine.certificateTrust.customCertificates.volumes" -}}
{{- with .Values.certificateTrust.customCertificates }}
{{-   range $trustSource := . }}
- name: custom-trust-{{ $trustSource.name }}
{{-     if $trustSource.configMap }}
  configMap:
    name: {{ $trustSource.configMap.name }}
    items:
      - key: {{ $trustSource.configMap.key }}
        path: {{ $trustSource.path }}
{{-     else if $trustSource.secret }}
  secret:
    secretName: {{ $trustSource.secret.name }}
    items:
      - key: {{ $trustSource.secret.key }}
        path: {{ $trustSource.path }}
{{-     else }}
{{-       fail "Expecting ConfigMap or Secret for a certificate trust" }}
{{-     end }}
{{-   end }}
{{- end }}
{{- end -}}

{{/*
Custom certificate trust volume mounts
*/}}
{{- define "document-engine.certificateTrust.customCertificates.volumeMounts" -}}
{{- with .Values.certificateTrust.customCertificates }}
{{-   range $trustSource := . }}
- name: custom-trust-{{ $trustSource.name }}
  mountPath: /certificate-stores-custom/{{ $trustSource.path }}
  subPath: {{ $trustSource.path }}
  readOnly: true
{{-   end }}
{{- end }}
{{- end -}}
