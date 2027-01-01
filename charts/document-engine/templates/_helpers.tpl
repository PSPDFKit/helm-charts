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
A digest can be supplied in image.tag to pin the exact image on every node.
Tagged shared-model deployments must pull the selected image rather than rely
on potentially stale node-local copies. Never remains available for explicitly
side-loaded local images.
*/}}
{{- define "document-engine.imageReference" -}}
{{- $tag := include "document-engine.imageTag" . }}
{{- if hasPrefix "sha256:" $tag }}
  {{- if not (regexMatch "^sha256:[a-fA-F0-9]{64}$" $tag) }}{{- fail "image.tag is not a valid sha256 image digest" }}{{- end }}
  {{- printf "%s@%s" .Values.image.repository $tag }}
{{- else }}
  {{- printf "%s:%s" .Values.image.repository $tag }}
{{- end }}
{{- end }}

{{- define "document-engine.imagePullPolicy" -}}
{{- $cache := .Values.modelCache | default dict }}
{{- if and $cache.enabled (not (hasPrefix "sha256:" (include "document-engine.imageTag" .))) (ne .Values.image.pullPolicy "Never") }}Always
{{- else }}{{ .Values.image.pullPolicy }}
{{- end }}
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

{{/*
Service account manifest. Takes a dict: root (the chart context), name, annotations
*/}}
{{- define "document-engine.serviceAccount" -}}
apiVersion: v1
kind: ServiceAccount
metadata:
  name: {{ .name }}
  labels:
    {{- include "document-engine.labels" .root | nindent 4 }}
  {{- with .annotations }}
  annotations:
    {{- toYaml . | nindent 4 }}
  {{- end }}
{{- end }}

{{/*
"true" when PostgreSQL sign-in uses a cloud token instead of a password
*/}}
{{- define "document-engine.database.tokenAuth" -}}
{{- if has .Values.database.postgres.auth (list "azure" "aws") }}true{{ end }}
{{- end }}

{{/*
Migration job name. Token sign-in: one job per release revision, at most 63 characters
*/}}
{{- define "document-engine.migrationJob.name" -}}
{{- $name := include "document-engine.fullname" . }}
{{- if include "document-engine.database.tokenAuth" . }}
{{- $suffix := printf "-db-migration-%v" .Release.Revision }}
{{- if gt (add (len $name) (len $suffix)) 63 }}
{{- $name = printf "%s-%s" (trunc (int (sub 54 (len $suffix))) $name | trimSuffix "-") (sha256sum $name | trunc 8) }}
{{- end }}
{{- printf "%s%s" $name $suffix }}
{{- else }}
{{- printf "%s-db-migration" $name }}
{{- end }}
{{- end }}

{{/*
Fail on sign-in settings that conflict or are incomplete
*/}}
{{- define "document-engine.database.validate" -}}
{{- $job := .Values.database.migrationJob }}
{{- $account := ($job.serviceAccount).name }}
{{- $token := include "document-engine.database.tokenAuth" . }}
{{- if and $token .Values.database.postgres.externalAdminSecretName }}
{{- fail "database.postgres.externalAdminSecretName needs auth: password. Use database.migrationJob.username instead" }}
{{- end }}
{{- if and $job.username (not $token) }}
{{- fail "database.migrationJob.username needs database.postgres.auth: azure or aws. With a password, use database.postgres.adminUsername" }}
{{- end }}
{{- if and $job.username (not $job.enabled) }}
{{- fail "database.migrationJob.username needs database.migrationJob.enabled: true" }}
{{- end }}
{{- if ne (empty $job.username) (empty $account) }}
{{- fail "Set database.migrationJob.username and database.migrationJob.serviceAccount.name together" }}
{{- end }}
{{- if and $account (eq $account (include "document-engine.serviceAccountName" .)) }}
{{- fail "database.migrationJob.serviceAccount.name must differ from the application's service account" }}
{{- end }}
{{- if $job.username }}
{{- range .Values.extraEnvs }}
{{- if eq .name "PG_ADMIN_USER" }}
{{- fail "Remove PG_ADMIN_USER from extraEnvs: with database.migrationJob.username it would also change the application's login" }}
{{- end }}
{{- end }}
{{- end }}
{{- end }}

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
Start of the envFrom list of the Document Engine pods and the migration job. A later entry overrides an earlier one
*/}}
{{- define "document-engine.envFrom.base" -}}
- configMapRef:
    name: {{ include "document-engine.fullname" . }}
- secretRef:
    name: {{ include "document-engine.fullname" . }}
{{- if and .Values.database.enabled
           .Values.database.postgres.externalSecretName }}
- secretRef:
    name: {{ .Values.database.postgres.externalSecretName }}
{{- end }}
{{- if and .Values.database.enabled
           .Values.database.migrationJob.enabled
           .Values.database.postgres.externalAdminSecretName }}
- secretRef:
    name: {{ .Values.database.postgres.externalAdminSecretName }}
{{- end }}
{{- end }}

{{/*
End of the same envFrom list. The migration job needs the remote source Secrets too: Document Engine checks
the remote source settings of the ConfigMap in every command
*/}}
{{- define "document-engine.envFrom.extra" -}}
{{- with .Values.remoteSources }}
{{- with .s3 }}
{{- with .externalSecretName }}
- secretRef:
    name: {{ . | quote }}
{{- end }}
{{- end }}
{{- with .azure }}
{{- with .externalSecretName }}
- secretRef:
    name: {{ . | quote }}
{{- end }}
{{- end }}
{{- end }}
{{- with .Values.extraEnvFrom }}
{{ toYaml . }}
{{- end }}
{{- end }}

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

{{/*
Each distinct image, profile, license configuration and storage configuration
has its own prepared source. The revision permits explicit re-preparation when
an external Secret changes or a mutable image tag is reused.
*/}}
{{- define "document-engine.modelCache.claimName" -}}
{{- $cache := .Values.modelCache }}
{{- $name := include "document-engine.fullname" . }}
{{- $identity := dict "name" $name "release" .Release.Name "format" "v1" "image" (include "document-engine.imageReference" .) "profile" $cache.profile "license" .Values.documentEngineLicense "size" $cache.size "storageClassName" $cache.storageClassName "accessModes" $cache.accessModes "revision" $cache.revision }}
{{- printf "%s-models-%s" (trunc 32 $name | trimSuffix "-") (toJson $identity | sha256sum | trunc 12) -}}
{{- end }}

{{- define "document-engine.modelCache.validate" -}}
{{- $cache := .Values.modelCache | default dict }}
{{- if $cache.enabled }}
  {{- range $key := list "profile" "size" "accessModes" "storageClassName" "revision" }}
    {{- if not (hasKey $cache $key) }}
      {{- fail (printf "modelCache.%s is missing. To enable model preparation when upgrading, use --reset-then-reuse-values (Helm 3.14 or later) or supply the complete modelCache configuration." $key) }}
    {{- end }}
  {{- end }}
  {{- if not (or .Values.documentEngineLicense.externalSecret.name .Values.documentEngineLicense.activationKey) }}
    {{- fail "modelCache requires a Data Extraction license via documentEngineLicense" }}
  {{- end }}
  {{- if and (eq $cache.profile "gpu") (not (dig "limits" "nvidia.com/gpu" "" (.Values.resources | toJson | fromJson))) }}
    {{- fail "GPU model serving requires resources.limits.nvidia.com/gpu" }}
  {{- end }}
  {{- if and (not (has "ReadWriteMany" $cache.accessModes)) (not (index (.Values.nodeSelector | default dict) "kubernetes.io/hostname")) }}
    {{- fail "Model preparation Job requires modelCache.accessModes containing ReadWriteMany, or nodeSelector.kubernetes.io/hostname to place preparation and serving on the same node" }}
  {{- end }}
  {{- range .Values.extraEnvs }}
    {{- if has .name (list "MODELS_PATH" "MODELS_CACHE_PATH" "MODELS_WARMUP_ON_STARTUP" "DATA_EXTRACTION_USE_CPU" "MAESTRO_WARMUP_INCLUDE_CUDA_RUNTIME") }}
      {{- fail (printf "Remove %s from extraEnvs: modelCache manages this setting" .name) }}
    {{- end }}
  {{- end }}
  {{- range .Values.extraVolumes }}
    {{- if has .name (list "models" "prepared-models") }}
      {{- fail (printf "Remove volume %s from extraVolumes: modelCache manages it" .name) }}
    {{- end }}
  {{- end }}
  {{- range .Values.extraVolumeMounts }}
    {{- if or (has .name (list "models" "prepared-models")) (has .mountPath (list "/models-cache" "/prepared-models")) }}
      {{- fail "modelCache manages the models and prepared-models mounts; remove the conflicting extraVolumeMounts entry" }}
    {{- end }}
  {{- end }}
  {{- range .Values.initContainers }}
    {{- if eq .name "check-prepared-models" }}
      {{- fail (printf "Remove init container %s: modelCache manages this name" .name) }}
    {{- end }}
  {{- end }}
{{- end }}
{{- end }}

{{- define "document-engine.modelEnv" -}}
- name: DATA_EXTRACTION_USE_CPU
  value: {{ eq .Values.modelCache.profile "cpu" | quote }}
- name: MODELS_PATH
  value: /prepared-models/Nutrient/NativeSDK
{{- end }}

{{/*
Preparation uses the chart's proxy and custom trust configuration. With
extraEnvFrom, keep these settings in an earlier ConfigMap so later external
sources and explicit extraEnvs have the same precedence as serving.
*/}}
{{- define "document-engine.modelCache.networkConfig" -}}
{{- $config := dict }}
{{- with .Values.config.proxy.http }}{{- $_ := set $config "HTTP_PROXY" . }}{{- end }}
{{- with .Values.config.proxy.https }}{{- $_ := set $config "HTTPS_PROXY" . }}{{- end }}
{{- with .Values.certificateTrust.downloaderTrustFileName }}{{- $_ := set $config "DOWNLOADER_CERT_FILE_PATH" (printf "/certificate-stores-custom/%s" .) }}{{- end }}
{{- if $config }}{{ toYaml $config }}{{- end }}
{{- end }}

{{- define "document-engine.modelCache.networkEnv" -}}
{{- $env := dict }}
{{- if not .Values.extraEnvFrom }}
  {{- with include "document-engine.modelCache.networkConfig" . }}
    {{- range $name, $value := fromYaml . }}
      {{- $_ := set $env $name (dict "name" $name "value" $value) }}
    {{- end }}
  {{- end }}
{{- end }}
{{- range .Values.extraEnvs }}
  {{- if has .name (list "HTTP_PROXY" "HTTPS_PROXY" "NO_PROXY" "http_proxy" "https_proxy" "no_proxy" "SSL_CERT_FILE" "SSL_CERT_DIR" "CURL_CA_BUNDLE" "REQUESTS_CA_BUNDLE" "DOWNLOADER_CERT_FILE_PATH") }}
    {{- $_ := set $env .name . }}
  {{- end }}
{{- end }}
{{- range $name, $value := $env }}
- {{- toYaml $value | nindent 2 }}
{{- end }}
{{- end }}

{{/* An imported environment must not redirect preparation away from its writable claim. */}}
{{- define "document-engine.modelCache.preparationEnv" -}}
{{- if .Values.extraEnvFrom }}
- name: MODELS_CACHE_PATH
  value: /models-cache
{{- if eq .Values.modelCache.profile "cpu" }}
- name: MAESTRO_WARMUP_INCLUDE_CUDA_RUNTIME
  value: "0"
{{- end }}
{{- end }}
{{- end }}

{{- define "document-engine.sourceMount" -}}
- name: prepared-models
  mountPath: /prepared-models
  readOnly: true
{{- end }}

{{/* Shared network egress rules for serving and model preparation pods. */}}
{{- define "document-engine.networkPolicy.egress" -}}
{{- if .Values.networkPolicy.allowExternalEgress }}
egress:
  - {}
{{- else }}
egress:
  # Allow dns resolution
  - ports:
      - port: 53
        protocol: UDP
      - port: 53
        protocol: TCP
  {{- if eq (include "document-engine.storage.postgres.enabled" .) "true"  }}
  - ports:
      - port: {{ .Values.database.postgres.port }}
        protocol: TCP
  {{- end }}
  {{- if .Values.assetStorage.s3.enabled }}
  - ports:
      - port: {{ .Values.assetStorage.s3.port }}
        protocol: TCP
  {{- end }}
  {{- if .Values.assetStorage.redis.enabled }}
  - ports:
      - port: {{ .Values.assetStorage.redis.port }}
        protocol: TCP
  {{- end }}
  {{- if .Values.allowRemoteAssetsInGeneration }}
  - ports:
      - port: 443
        protocol: TCP
  {{- end }}
  {{- if .Values.observability.metrics.statsd.enabled }}
  - ports:
      - port: {{ .Values.observability.metrics.statsd.port }}
        protocol: TCP
  {{- end }}
  {{- if .Values.networkPolicy.extraEgress }}
  {{- tpl (toYaml .Values.networkPolicy.extraEgress) . | nindent 2 }}
  {{- end }}
{{- end }}
{{- end }}
