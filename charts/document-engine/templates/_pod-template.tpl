{{/*
Pod template shared between Deployment and StatefulSet.
*/}}
{{- define "document-engine.podTemplate" -}}
metadata:
  annotations:
    checksum/config: {{ include (print $.Template.BasePath "/configmap.yaml") . | sha256sum }}
    checksum/secret: {{ include (print $.Template.BasePath "/secret.yaml") . | sha256sum }}
  {{- with .Values.podAnnotations }}
    {{- toYaml . | nindent 4 }}
  {{- end }}
  labels:
    {{- include "document-engine.labels" . | nindent 4 }}
    {{- with .Values.podLabels }}
    {{- toYaml . | nindent 4 }}
    {{- end }}
    {{- with .Values.deploymentExtraSelectorLabels }}
    {{- toYaml . | nindent 4 }}
    {{- end }}
spec:
  {{- with .Values.imagePullSecrets }}
  imagePullSecrets:
    {{- toYaml . | nindent 4 }}
  {{- end }}
  serviceAccountName: {{ include "document-engine.serviceAccountName" . }}
  securityContext:
    {{- toYaml .Values.podSecurityContext | nindent 4 }}
  {{- $cache := .Values.modelCache }}
  {{- $source := and $cache.enabled $cache.sourceClaim }}
  {{- $prepare := and $cache.enabled (eq $cache.warmup "init") }}
  {{- if $cache.enabled }}
    {{- if not (include "document-engine.isStatefulSet" .) }}
      {{- fail "modelCache requires workloadType=StatefulSet for a private claim per replica" }}
    {{- end }}
    {{- if not .Values.image.tag }}
      {{- fail "modelCache requires an explicit image.tag for Document Engine 1.22.0 or later" }}
    {{- end }}
    {{- if not (or .Values.documentEngineLicense.externalSecret.name .Values.documentEngineLicense.activationKey) }}
      {{- fail "modelCache requires a Data Extraction license via documentEngineLicense" }}
    {{- end }}
    {{- if and (eq $cache.profile "gpu") (not (dig "limits" "nvidia.com/gpu" "" (.Values.resources | toJson | fromJson))) }}
      {{- fail "GPU preparation requires resources.limits.nvidia.com/gpu" }}
    {{- end }}
  {{- end }}
  {{- if or .Values.initContainers $prepare }}
  initContainers:
    {{- with .Values.initContainers }}
    {{- toYaml . | nindent 4 }}
    {{- end }}
    {{- if $prepare }}
    - name: prepare-models
      image: "{{ .Values.image.repository }}:{{ include "document-engine.imageTag" . }}"
      imagePullPolicy: {{ .Values.image.pullPolicy }}
      args: ["/sbin/pspdfkit", "warmup"]
      securityContext:
        {{- toYaml .Values.securityContext | nindent 8 }}
      resources:
        {{- toYaml .Values.resources | nindent 8 }}
      env:
        - name: ACTIVATION_KEY
          valueFrom:
            secretKeyRef:
              {{- if .Values.documentEngineLicense.externalSecret.name }}
              name: {{ .Values.documentEngineLicense.externalSecret.name }}
              key: {{ .Values.documentEngineLicense.externalSecret.key }}
              {{- else }}
              name: {{ include "document-engine.fullname" . }}
              key: ACTIVATION_KEY
              {{- end }}
        {{- include "document-engine.modelEnv" . | nindent 8 }}
      volumeMounts:
        - name: models
          mountPath: /models-cache
        {{- if $source }}
        {{- include "document-engine.sourceMount" . | nindent 8 }}
        {{- end }}
    {{- end }}
  {{- end }}
  containers:
    - name: {{ .Chart.Name }}
      envFrom:
        {{- include "document-engine.envFrom.base" . | nindent 8 }}
      {{- with .Values.assetStorage }}
        {{- if and (eq (include "document-engine.storage.s3.enabled" $) "true")
                   .s3.externalSecretName }}
        - secretRef:
            name: {{ .s3.externalSecretName }}
        {{- end }}
        {{- if and (eq (include "document-engine.storage.azure.enabled" $) "true")
                   .azure.externalSecretName }}
        - secretRef:
            name: {{ .azure.externalSecretName }}
        {{- end }}
        {{- if and .redis.enabled
                   .redis.externalSecretName }}
        - secretRef:
            name: {{ .redis.externalSecretName  }}
        {{- end }}
      {{- end }}
      {{- with include "document-engine.envFrom.extra" . }}
        {{- . | trim | nindent 8 }}
      {{- end }}
      env:
        - name: POD_IP
          valueFrom:
            fieldRef:
              fieldPath: status.podIP
      {{- if .Values.documentEngineLicense.externalSecret.name }}
        - name: ACTIVATION_KEY
          valueFrom:
            secretKeyRef:
              name: {{ .Values.documentEngineLicense.externalSecret.name }}
              key: {{ .Values.documentEngineLicense.externalSecret.key }}
      {{- end }}
      {{- if .Values.apiAuth.externalSecret.name }}
        {{- with .Values.apiAuth }}
          {{- if .externalSecret.apiTokenKey }}
        - name: API_AUTH_TOKEN
          valueFrom:
            secretKeyRef:
              name: {{ .externalSecret.name }}
              key: {{ .externalSecret.apiTokenKey }}
          {{- end }}
          {{- if .externalSecret.secretKeyBaseKey }}
        - name: SECRET_KEY_BASE
          valueFrom:
            secretKeyRef:
              name: {{ .externalSecret.name }}
              key: {{ .externalSecret.secretKeyBaseKey }}
          {{- end }}
          {{- if and .jwt.enabled .externalSecret.jwtPublicKeyKey }}
        - name: JWT_PUBLIC_KEY
          valueFrom:
            secretKeyRef:
              name: {{ .externalSecret.name }}
              key: {{ .externalSecret.jwtPublicKeyKey }}
          {{- end }}
          {{- if and .jwt.enabled .externalSecret.jwtAlgorithmKey }}
        - name: JWT_ALGORITHM
          valueFrom:
            secretKeyRef:
              name: {{ .externalSecret.name }}
              key: {{ .externalSecret.jwtAlgorithmKey }}
          {{- end }}
        {{- end }}
      {{- end }}
      {{- if .Values.config.asyncJobEncryption.externalSecret.name }}
        - name: ASYNC_JOB_ENCRYPTION_KEYS
          valueFrom:
            secretKeyRef:
              name: {{ .Values.config.asyncJobEncryption.externalSecret.name }}
              key: {{ .Values.config.asyncJobEncryption.externalSecret.key }}
      {{- end }}
      {{- if and .Values.dashboard.enabled
                 .Values.dashboard.auth.externalSecret.name}}
        - name: DASHBOARD_USERNAME
          valueFrom:
            secretKeyRef:
              name: {{ .Values.dashboard.auth.externalSecret.name }}
              key: {{ .Values.dashboard.auth.externalSecret.usernameKey }}
        - name: DASHBOARD_PASSWORD
          valueFrom:
            secretKeyRef:
              name: {{ .Values.dashboard.auth.externalSecret.name }}
              key: {{ .Values.dashboard.auth.externalSecret.passwordKey }}
      {{- end }}
      {{- if $cache.enabled }}
        {{- include "document-engine.modelEnv" . | nindent 8 }}
      {{- end }}
      {{- with .Values.extraEnvs }}
        {{- toYaml . | nindent 8 }}
      {{- end }}
      securityContext:
        {{- toYaml .Values.securityContext | nindent 8 }}
      image: "{{ .Values.image.repository }}:{{ include "document-engine.imageTag" . }}"
      imagePullPolicy: {{ .Values.image.pullPolicy }}
      ports:
        - name: api
          containerPort: {{ .Values.config.port }}
          protocol: TCP
        {{- if .Values.observability.metrics.prometheusEndpoint.enabled }}
        - name: metrics
          containerPort: {{ .Values.observability.metrics.prometheusEndpoint.port }}
          protocol: TCP
        {{- end }}
      {{- if .Values.startupProbe }}
      startupProbe: {{ toYaml .Values.startupProbe | nindent 8 }}
      {{- end }}
      {{- if .Values.livenessProbe }}
      livenessProbe: {{ toYaml .Values.livenessProbe | nindent 8 }}
      {{- end }}
      {{- if .Values.readinessProbe }}
      readinessProbe: {{ toYaml .Values.readinessProbe | nindent 8 }}
      {{- end }}
      resources:
        {{- toYaml .Values.resources | nindent 8 }}
      {{- if or .Values.extraVolumeMounts
                .Values.certificateTrust.digitalSignatures
                .Values.certificateTrust.customCertificates
                (include "document-engine.isStatefulSet" .) }}
      volumeMounts:
        {{- if (include "document-engine.isStatefulSet" .) }}
        {{- if $cache.enabled }}
        - name: models
          mountPath: /models-cache
          readOnly: {{ not (or $cache.allowDownload (eq $cache.warmup "startup")) }}
        {{- end }}
        {{- if $source }}
        {{- include "document-engine.sourceMount" . | nindent 8 }}
        {{- end }}
        - name: data
          mountPath: {{ .Values.persistence.mountPath }}
        {{- end }}
        {{- with .Values.extraVolumeMounts }}
        {{- toYaml . | nindent 8 }}
        {{- end }}
        {{- with .Values.certificateTrust.digitalSignatures }}
        {{-   range $trustSource := . }}
        - name: signing-trust-{{ $trustSource.name }}
          mountPath: /certificate-stores/{{ $trustSource.path }}
          subPath: {{ $trustSource.path }}
          readOnly: true
        {{-   end }}
        {{- end }}
        {{- include "document-engine.certificateTrust.customCertificates.volumeMounts" . | nindent 8 }}
      {{- end }}
      {{- with .Values.lifecycle }}
      lifecycle:
        {{- toYaml . | nindent 8 }}
      {{- end }}
  {{- if (eq (include "document-engine.envoySidecar.enabled" . ) "true" ) }}
    - name: envoy-sidecar
      image: "{{ .Values.envoySidecar.image.repository }}:{{ .Values.envoySidecar.image.tag }}"
      imagePullPolicy: {{ .Values.envoySidecar.image.pullPolicy }}
      ports:
        - name: envoy
          containerPort: {{ .Values.envoySidecar.port }}
          protocol: TCP
        - name: envoy-admin
          containerPort: {{ .Values.envoySidecar.adminPort }}
          protocol: TCP
      resources:
        {{- toYaml .Values.envoySidecar.resources | nindent 8 }}
      volumeMounts:
        - name: envoy-config
          mountPath: /etc/envoy
          readOnly: true
      command:
        - envoy
        - -c
        - /etc/envoy/envoy.yaml
  {{- end }}
  {{- if .Values.sidecars }}
    {{ toYaml .Values.sidecars | nindent 4 }}
  {{- end }}
  {{- if or $source .Values.extraVolumeMounts
            .Values.certificateTrust.digitalSignatures
            .Values.certificateTrust.customCertificates
            .Values.envoySidecar.enabled }}
  volumes:
    {{- if $source }}
    - name: prepared-models
      persistentVolumeClaim:
        claimName: {{ $cache.sourceClaim | quote }}
        readOnly: true
    {{- end }}
    {{- if (eq (include "document-engine.envoySidecar.enabled" . ) "true" ) }}
    - name: envoy-config
      configMap:
        name: {{ include "document-engine.fullname" . }}-envoy-sidecar
    {{- end }}
    {{- with .Values.extraVolumes }}
    {{ toYaml . | nindent 4 }}
    {{- end }}
    {{- with .Values.certificateTrust.digitalSignatures }}
    {{-   range $trustSource := . }}
    - name: signing-trust-{{ $trustSource.name }}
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
    {{- include "document-engine.certificateTrust.customCertificates.volumes" . | nindent 4 }}
  {{- end }}
  {{- with (include "document-engine.scheduling" .) }}
{{ . | nindent 2 }}
  {{- end }}
  {{- if .Values.terminationGracePeriodSeconds }}
  terminationGracePeriodSeconds: {{ .Values.terminationGracePeriodSeconds }}
  {{- end }}
{{- end -}}
