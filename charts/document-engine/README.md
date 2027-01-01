# Document Engine Helm chart

![Version: 8.13.0](https://img.shields.io/badge/Version-8.13.0-informational?style=flat-square) ![Type: application](https://img.shields.io/badge/Type-application-informational?style=flat-square) ![AppVersion: 1.21.0](https://img.shields.io/badge/AppVersion-1.21.0-informational?style=flat-square)

Document Engine is a backend software for processing documents and powering automation workflows.

**Homepage:** <https://www.nutrient.io/sdk/document-engine>

* [Using this chart](#using-this-chart)
* [Database and asset storage](#database-and-asset-storage)
  * [PostgreSQL](#postgresql)
  * [PostgreSQL without a password](#postgresql-without-a-password)
  * [Object storage](#object-storage)
  * [Cloud identity](#cloud-identity)
  * [Rendering cache](#rendering-cache)
  * [Persistent local cache](#persistent-local-cache)
* [Data Extraction model preparation](#data-extraction-model-preparation)
  * [GPU](#gpu)
  * [CPU](#cpu)
  * [Preparation Job](#preparation-job)
  * [Shared prepared models](#shared-prepared-models)
  * [Upgrading model preparation](#upgrading-model-preparation)
* [Integrations](#integrations)
  * [AWS ALB](#aws-alb-integration)
  * [Gateway API](#gateway-api)
    * [AWS ALB Controller with Gateway API](#aws-alb-controller-with-gateway-api)
    * [AWS VPC Lattice](#aws-vpc-lattice)
  * [CloudNativePG operator](#cloudnativepg-operator)
* [Values](#values)
  * [Document Engine License](#document-engine-license)
  * [API authentication](#api-authentication)
  * [Configuration options](#configuration-options)
  * [Certificate trust](#certificate-trust)
  * [Database](#database)
  * [Document lifecycle](#document-lifecycle)
  * [Asset storage](#asset-storage)
  * [Statefulness](#statefulness)
  * [Digital signatures](#digital-signatures)
  * [Document conversion](#document-conversion)
  * [Clustering](#clustering)
  * [Document Authoring](#document-authoring)
  * [Remote sources](#remote-sources)
  * [Dashboard](#dashboard)
  * [Environment](#environment)
  * [Metadata](#metadata)
  * [Networking](#networking)
  * [Observability](#observability)
  * [Data Extraction](#data-extraction)
  * [Pod lifecycle](#pod-lifecycle)
  * [Scheduling](#scheduling)
  * [Storage resource definitions](#storage-resource-definitions)
  * [Other Values](#other-values)
* [Contribution](#contribution)
* [License](#license)
* [Support, Issues and License Questions](#support-issues-and-license-questions)

## Maintainers

| Name | Email | Url |
| ---- | ------ | --- |
| Nutrient | <support@nutrient.io> | <https://www.nutrient.io> |

## Using this chart

### Adding the repository

```shell
helm repo add nutrient https://pspdfkit.github.io/helm-charts
helm repo update
```

### Installing Document Engine

```shell
helm upgrade --install \
     --namespace document-engine --create-namespace \
     document-engine nutrient/document-engine \
     -f ./document-engine-values.yaml
```

### Dependencies

Schema is generated using [helm values schema json plugin](https://github.com/losisin/helm-values-schema-json).

`README.md` is generated with [helm-docs](https://github.com/norwoodj/helm-docs).

### Upgrade

> [!NOTE]
> Please consult the [changelog](/charts/document-engine/CHANGELOG.md)

## Database and asset storage

### PostgreSQL

In order to have full Document Engine API supported, be able to integrate with Nutrient Web SDK, a database is necessary.

The chart does not provide means to install PostgreSQL database, object storage or Redis for rendering cache.

Instead, we recommend to manage these resources externally, e.g., on the cloud provider level.

However, the chart suggests generation of PostgreSQL Cluster custom resource provided by [CloudNativePG](https://cloudnative-pg.io/) operator.

CloudNativePG is not the only possible solution, and we recommend to also consider [StackGres](https://stackgres.io/), [Zalando Postgres Operator](https://github.com/zalando/postgres-operator).

### PostgreSQL without a password

With `database.postgres.auth` set to `azure` or `aws`, Document Engine 1.22.0 or later signs in to PostgreSQL with a token from Microsoft Entra ID or AWS IAM. The chart then sets `PGAUTH`, always turns on TLS, and generates no database password.

In the examples, the application and the migration job have separate identities. The application signs in as `de-runtime`, which needs only to read and write data. The migration job signs in as `de-migrate`, which changes the database schema. The chart creates both service accounts; with `serviceAccount.create: false`, create them yourself. See [Cloud identity](#cloud-identity) for how pods get their identity.

First create the two cloud identities and the two PostgreSQL roles. See [PostgreSQL cloud authentication](https://www.nutrient.io/guides/document-engine/configuration/postgresql-cloud-authentication/), which also covers moving an existing database to a separate migration role.

Azure Database for PostgreSQL, with AKS workload identity:

```yaml
cloudNativePG:
  enabled: false
serviceAccount:
  name: de-runtime
  annotations:
    azure.workload.identity/client-id: "<runtime client ID>"
podLabels:
  azure.workload.identity/use: "true"
database:
  postgres:
    auth: azure
    host: example.postgres.database.azure.com
    username: de-runtime
  migrationJob:
    enabled: true
    username: de-migrate
    serviceAccount:
      name: de-migrate
      annotations:
        azure.workload.identity/client-id: "<migration client ID>"
```

Amazon RDS or Aurora, with EKS IAM roles for service accounts. With EKS Pod Identity, leave out the annotations. Document Engine needs the RDS certificate authorities, so create this ConfigMap first:

```shell
kubectl create namespace document-engine
curl -fsSLO https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem
kubectl create configmap rds-ca --namespace document-engine --from-file=global-bundle.pem
```

```yaml
cloudNativePG:
  enabled: false
serviceAccount:
  name: de-runtime
  annotations:
    eks.amazonaws.com/role-arn: "<runtime role ARN>"
certificateTrust:
  customCertificates:
    - name: rds
      path: rds-ca.pem
      configMap:
        name: rds-ca
        key: global-bundle.pem
database:
  postgres:
    auth: aws
    host: example.abc123.eu-west-1.rds.amazonaws.com
    username: de-runtime
    tls:
      trustFileName: rds-ca.pem
  migrationJob:
    enabled: true
    username: de-migrate
    serviceAccount:
      name: de-migrate
      annotations:
        eks.amazonaws.com/role-arn: "<migration role ARN>"
```

Set `PG_AWS_REGION` in `extraEnvs` if the pods have no `AWS_REGION`, or if the database is in another region.

Install with the [command above](#installing-document-engine), in the namespace that both cloud identities trust, and add `--wait --wait-for-jobs --cleanup-on-fail --timeout 15m`. The application restarts until the migrations finish. If the command fails, check that no migration job is still running before you try again.

To use one login for both, leave out `migrationJob`. The application then migrates the database when it starts, so its role needs the permissions of the migration role. On Azure, these include `azure_pg_admin`.

Limits:

* The application and the migration job both get `extraEnvs`, `extraEnvFrom` and most external Secrets. With separate logins, don't use any of them to set an identity: `AZURE_CLIENT_ID`, the `PG_AZURE_*` variables, or the `PG_AWS_*` keys and role. `PG_AWS_REGION` is fine.
* With separate logins on Azure, use workload identity for asset storage too, as in the example. If asset storage needs a service principal, the application also signs in to PostgreSQL as that principal:
  * Set `database.postgres.username` to its role, and the principal under `assetStorage.azure`. Don't set `AZURE_CLIENT_SECRET` or `AZURE_CLIENT_CERTIFICATE_PATH` in `extraEnvs`: the chart sets both to empty on the migration job, and Helm 4 refuses to install a variable that is set twice.
  * Move the `azure.workload.identity/use` label from `podLabels` to `database.migrationJob.podLabels`, so that only the migration job uses workload identity.
* The migration job also runs the `initContainers` and `sidecars` of the application, with its volumes, under the job's identity. A sidecar that doesn't exit keeps the job from completing. Define it in `initContainers` with `restartPolicy: Always` instead (Kubernetes 1.29 or later).
* Keep `PGAUTH`, `PGSSL`, `PG_ADMIN_USER`, `PG_ADMIN_PASSWORD` and `PG_OPERATION_USER` out of external Secrets.
* `helm rollback` runs the migration job of the restored revision again. It doesn't undo a schema change.
* Helm gives the migration job a new name on each upgrade. Argo CD and `helm template` don't, so delete the old job there before you change the Document Engine version or a value that the job uses, and when grants must run again. If a new version's migrations don't run, the application doesn't start.

## Object storage

To offload the bulk of binary storage from the database,
Document Engine can [utilise](https://www.nutrient.io/guides/document-engine/configuration/asset-storage/) S3-compatible object storage or Azure Blob Storage.

In addition to the managed services (Amazon S3, Google Cloud Storage, many others), there are also options for self-hosting, including, but not limited to [Ceph](https://ceph.io/en/), [Garage](https://garagehq.deuxfleurs.fr/).

The latter is a lightweight way to implement S3-compatible buckets in a vendor-agnostic way.
However, this chart does not attempt to manage Garage resources directly.

## Cloud identity

With the pod's own cloud identity instead of keys or passwords, Document Engine can read S3 or Azure Blob Storage, for asset storage and for remote sources, and [sign in to PostgreSQL](#postgresql-without-a-password).
Remote sources (`remoteSources`, `config.allowRemoteDocuments`) and Microsoft Entra credentials for Azure asset storage need Document Engine 1.22.0 or later.

`config.allowRemoteDocuments: true` allows URL remote sources only. To create documents from S3 or Azure Blob Storage, list them, for example `url,s3,azure`.

| Consumer | Uses the pod's identity when | Its own settings | Note |
|---|---|---|---|
| Asset storage | No key, connection string or service principal is set | `assetStorage.s3.*`, `assetStorage.azure.*` | |
| Remote sources | Nothing of its own is set | `remoteSources.*` | On Azure, it inherits asset storage's service principal, and can then read the asset container |
| PostgreSQL, application | `database.postgres.auth` is `azure` or `aws` | None in the chart | If asset storage uses a service principal, it signs in as that principal: `database.postgres.username` must be its role |
| PostgreSQL, migration job with its own login | `database.migrationJob.serviceAccount` has a cloud identity, and no `PG_AZURE_*` or `PG_AWS_*` identity is set | `database.migrationJob.*` | Never uses asset storage's service principal. On Azure, it takes the `azure.workload.identity/use` label from the top-level `podLabels`. If the application doesn't have the label, set it in `database.migrationJob.podLabels` |

### AWS

* **IRSA:** annotate the service account with the IAM role, and leave the S3 keys empty:

  ```yaml
  serviceAccount:
    annotations:
      eks.amazonaws.com/role-arn: arn:aws:iam::111122223333:role/document-engine
  ```

* **EKS Pod Identity:** create a Pod Identity association for the chart's service account. The chart needs no annotation. Needs Document Engine 1.22.0 or later.
* To read remote sources with another role, set `remoteSources.s3.roleArn` (and `remoteSources.s3.externalId` if its trust policy requires one).
  With EKS Pod Identity, the trust policy of that role must also allow `sts:TagSession`, in a statement without the `sts:ExternalId` condition. Otherwise AWS denies access.

### Azure

* **AKS workload identity:** label the pods and annotate the service account with the client ID of the identity:

  ```yaml
  podLabels:
    azure.workload.identity/use: "true"
  serviceAccount:
    annotations:
      azure.workload.identity/client-id: 00000000-0000-0000-0000-000000000000
  ```

  For asset storage, set `assetStorage.azure.accountName` and `assetStorage.azure.container`, and no key or connection string.
* **Service principal:** set `tenantId`, `clientId`, and `clientSecret` or `clientCertificatePath`, under `assetStorage.azure` or `remoteSources.azure`.
  Mount a certificate file from a Kubernetes Secret with `extraVolumes` and `extraVolumeMounts`: it holds the private key.
  With `assetStorage.azure.externalSecretName`, the chart ignores `assetStorage.azure.accountName`, `accountKey`, `connectionString` and `clientSecret`:
  the Secret must hold `AZURE_STORAGE_ACCOUNT_NAME` or `AZURE_STORAGE_ACCOUNT_CONNECTION_STRING`, and `AZURE_CLIENT_SECRET` if you use a client secret.
  Leave out `AZURE_STORAGE_ACCOUNT_KEY`, and `AccountKey` in the connection string: Document Engine uses an account key instead of the service principal.

Without settings of its own, the Azure remote source uses the same Microsoft Entra identity as asset storage, its service principal included.
Everyone who can create documents can then read the asset container. To keep them apart, give the remote source its own identity under `remoteSources.azure`.

> [!WARNING]
> The workload identity webhook sets `AZURE_CLIENT_ID` and `AZURE_TENANT_ID` on the container, and those win over the chart's values.
> With the `azure.workload.identity/use` label, leave `assetStorage.azure.tenantId`, `clientId`, `clientSecret` and `clientCertificatePath` empty.
> To read remote sources with another identity, set `remoteSources.azure.clientId`: that identity must trust the same service account.

## Rendering cache

Rendering of frequently accessed files can be optimised using [Redis cache](https://www.nutrient.io/guides/document-engine/configuration/cache/).

Public cloud vendors offer managed services (e.g., Amazon ElastiCache),
but there are also well known open source alternatives for Redis clusters operations,
e.g., [Redis operator](https://ot-container-kit.github.io/redis-operator/guide/).

## Persistent local cache

It is possible to improve "warm up" time of restarted and new Document Engine pods by enabling [statefulness](#statefulness).
Note that the size of the volumes (`persistence.size`) must be larger than the local cache size limit (`assetStorage.localCacheSizeMegabytes`).

## Data Extraction model preparation

Data Extraction model preparation requires Document Engine 1.22.0 or later and a license with Data Extraction enabled.

We recommend `--timeout 15m` for CPU and `--timeout 20m` for GPU cold model preparation and rollout. In our tests, cold preparation took 10–12 minutes on CPU and approximately 15–17 minutes for GPU.

### GPU

GPU is recommended for Data Extraction and requires a supported NVIDIA driver, runtime and device plugin.

Example for a Deployment with GPU model preparation and a shared model source across nodes:

```yaml
modelCache:
  enabled: true
  profile: gpu
  size: 27Gi
  accessModes: [ReadWriteMany]
nodeSelector:
  kubernetes.io/os: linux
  kubernetes.io/arch: amd64
resources:
  limits:
    nvidia.com/gpu: 1
```

The preparation Job sets `MAESTRO_WARMUP_INCLUDE_CUDA_RUNTIME=1` to include CUDA runtime resources without reserving a GPU. Cold preparation without GPU access completed in 14m 55s, using 18.74 GiB final and 22.08 GiB peak model-cache storage. Serving containers still require GPU access.

### CPU

Example for the same Deployment setup using the CPU profile, which excludes CUDA runtime resources even on a GPU-capable host (`DATA_EXTRACTION_USE_CPU=true`):

```yaml
modelCache:
  enabled: true
  profile: cpu
  size: 15Gi
  accessModes: [ReadWriteMany]
```

For both examples, use a `ReadWriteMany` storage class accessible from all preparation and serving nodes, and set `modelCache.storageClassName` if necessary. Preparation and serving must use the same operating system and architecture, even for a multi-architecture image tag. The chart applies `nodeSelector` to both workloads; select the intended platform for CPU deployments as well. The container user must be able to write to the claim during preparation.

For a single-node CPU or GPU installation, use `ReadWriteOnce` instead and pin both the preparation Job and serving pods to the same named node. For GPU, choose a node with GPU access. Add the following settings to either example:

```yaml
modelCache:
  accessModes: [ReadWriteOnce]
nodeSelector:
  kubernetes.io/hostname: YOUR_NODE_NAME
```

The preparation Job runs once before Helm installs or upgrades the workload. Serving pods mount the prepared claim read-only at `/prepared-models` and copy the models they need into a private writable `/models-cache`. Replacing or scaling the workload does not require another remote download when the source contains the required models. GPU shared-source serving with extracted CUDA runtime resources is still under verification; separate GPU preparation alone does not establish serving compatibility.

`modelCache.size` sets both the claim capacity and the per-pod cache limit. Reserve 27 GiB of disk-backed ephemeral storage for each GPU serving pod or 15 GiB for each CPU serving pod, in addition to the shared claim and other storage. For example, two GPU pods need 54 GiB for their private caches; count new and old pods that overlap during rollout.
The preparation Job inherits the serving container's CPU and memory resources. Our GPU preparation completed with 3 GiB of RAM and CPU preparation with 2 GiB. These are preparation figures, not serving-memory requirements; processing memory depends on the actions and documents.

### Preparation Job

The preparation Job runs `pspdfkit warmup` and can download missing models before serving starts. Document Engine disables runtime model downloads by default. To allow them in each pod's private cache, set the native `MODELS_ALLOW_DOWNLOAD` environment variable through `extraEnvs`:

```yaml
extraEnvs:
  - name: MODELS_ALLOW_DOWNLOAD
    value: "true"
```

Check the preparation Job logs with `kubectl logs job/JOB -c prepare-models` if preparation fails because of license, connectivity, permissions or insufficient storage. For a failed or timed-out Job, check whether it is still running. Before retrying Helm, stop it and wait for its pods to terminate (`kubectl delete job JOB --cascade=foreground --wait=true`). Never allow two preparers to write the same cache at once.

The preparation Job uses the configured HTTP(S) proxy and custom certificate mounts, and inherits `extraEnvFrom`. Set additional proxy or CA environment variables in `extraEnvs`; these override imported settings. Any external Secrets and ConfigMaps referenced by preparation must already exist before Helm runs the pre-install or pre-upgrade Job. With restricted egress, permit license activation and model downloads (or the configured proxy) via `networkPolicy.extraEgress`.

Activation and external AI providers may still require a network connection even when runtime model downloads are disabled.

For other preparation modes, leave `modelCache` disabled and use the existing chart settings (`extraVolumes`, `extraVolumeMounts`, `initContainers` and `extraEnvs`) to configure a private writable `/models-cache`. Run `pspdfkit warmup` from an init container to prepare each pod, or set the native `MODELS_WARMUP_ON_STARTUP=true` to prepare at application startup. For startup preparation, the default `startupProbe.failureThreshold: 240` with `periodSeconds: 5` allows 20 minutes for GPU; use `failureThreshold: 180` for CPU (15 minutes). Deployments also default to `progressDeadlineSeconds: 1500` (25 minutes) to allow time for long startup before reporting a stalled rollout. This deadline reports a stalled Deployment rollout; it does not restart containers and does not apply to StatefulSets. If you increase the startup allowance, allow more time for Deployment progress and Helm waiting as well. For on-demand downloads without warmup, use `MODELS_ALLOW_DOWNLOAD=true`. A fully prepared external source can also be configured as shown below.

### Shared prepared models

To use an externally prepared model claim, leave `modelCache` disabled and configure the existing chart volume and environment settings. For example, for a CPU deployment where the claim contains the model source directory `models`:

```yaml
modelCache:
  enabled: false
extraVolumes:
  - name: prepared-models
    persistentVolumeClaim:
      claimName: prepared-models
      readOnly: true
  - name: models
    emptyDir:
      sizeLimit: 15Gi
extraVolumeMounts:
  - name: prepared-models
    mountPath: /prepared-models
    readOnly: true
  - name: models
    mountPath: /models-cache
extraEnvs:
  - name: DATA_EXTRACTION_USE_CPU
    value: "true"
  - name: MODELS_PATH
    value: /prepared-models/models
```

Prepare the claim with the same image, license, profile, operating system and architecture as the serving pods before installing or upgrading. Set `MODELS_PATH` to the actual model source directory in the mounted claim (for a standard warmup cache root, this is `/prepared-models/Nutrient/NativeSDK`). The source must support concurrent readers on the intended nodes. Keep a separate writable `/models-cache` for each pod. Use the same immutable image reference for preparation and serving. Leave runtime downloads and startup warmup disabled (the Document Engine defaults).

> [!WARNING]
> Never share a writable model directory between replicas. When using the chart-managed `modelCache`, do not duplicate its environment variables in `extraEnvs` or `extraEnvFrom`, in particular `MODELS_PATH` and `MODELS_CACHE_PATH`. Preparation explicitly pins the cache directory to `/models-cache` when importing external environment sources, so the ready marker cannot be written for a different cache.

### Upgrading model preparation

For existing releases, ordinary Helm upgrades use the new defaults but retain explicitly set startup probe values. When upgrading with `--reuse-values`, a previous startup probe threshold (including the old default of 5) is retained. Use `--reset-then-reuse-values` (Helm 3.14 or later) to adopt new chart defaults while retaining explicitly set values, or set `startupProbe.failureThreshold: 240` (180 for CPU) explicitly. To enable the new `modelCache` feature on a release that predates it, use `--reset-then-reuse-values` or provide all of its settings.

Changes to the image, profile, license or prepared-claim storage configuration select a new versioned source claim. Keep image tags immutable or use a digest. The chart uses `Always` for tag-based shared preparation (`Never` is retained for side-loaded images). Change `modelCache.revision` if the contents of an external license Secret or a reused image tag change, or if the preparation platform changes. Changing the node selector alone does not create a new generation; an existing ready marker can cause preparation to be skipped. For an externally prepared source, use a new claim; never modify a source used by serving pods.

The chart retains versioned preparation Jobs, source claims, NetworkPolicies and preparation ConfigMaps (when used), including during uninstall, to reuse an unchanged source and support rollback. Inspect them with `kubectl get pvc,job,networkpolicy,configmap -l app.kubernetes.io/instance=RELEASE`. Remove obsolete versioned preparation resources only when no pods use them and rollback is no longer required.

The shared preparation Job does not add a volume claim template to a StatefulSet or change the workload type.

## Integrations

### AWS ALB integration

When using an Application Load Balancer in front of Document Engine, it needs to have the pod lifecycle aligned with Document Engine.

Specifically:

* A pod needs to stay alive longer than [target group deregistration delay](https://docs.aws.amazon.com/elasticloadbalancing/latest/APIReference/API_TargetGroupAttribute.html). This can be achieved using `lifecycle` and `terminationGracePeriodSeconds` values.
* As in any other case for Document Engine, all timeouts should be smaller than `terminationGracePeriodSeconds`, especially `config.requestTimeoutSeconds`, so that nothing is still running when Kubernetes sends `SIGKILL`. What keeps a long request from being interrupted is the pod leaving rotation before `SIGTERM`, which is what `lifecycle` is for.
* As common for ALB, [load balancer idle timeout](https://docs.aws.amazon.com/elasticloadbalancing/latest/APIReference/API_LoadBalancerAttribute.html) should be greater than the target group deregistration delay.

Here's an example of configuration subset to use with [AWS Load Balancer Controller](https://kubernetes-sigs.github.io/aws-load-balancer-controller/), passing platform service parameters as [ingress annotations](https://kubernetes-sigs.github.io/aws-load-balancer-controller/latest/guide/ingress/annotations/):

```yaml
config:
  requestTimeoutSeconds: 180
  urlFetchTimeoutSeconds: 120
  generationTimeoutSeconds: 120
  workerTimeoutSeconds: 150
  readAnnotationBatchTimeoutSeconds: 120
terminationGracePeriodSeconds: 330
lifecycle:
  preStop:
    sleep:
      seconds: 305
ingress:
  annotations:
    alb.ingress.kubernetes.io/scheme: internet-facing
    alb.ingress.kubernetes.io/ssl-redirect: '443'
    alb.ingress.kubernetes.io/healthcheck-path: /healthcheck
    alb.ingress.kubernetes.io/success-codes: '200'
    alb.ingress.kubernetes.io/healthy-threshold-count: '2'
    alb.ingress.kubernetes.io/healthcheck-interval-seconds: '5'
    alb.ingress.kubernetes.io/healthcheck-timeout-seconds: '2'
    alb.ingress.kubernetes.io/load-balancer-attributes: >-
      routing.http2.enabled=true,
      idle_timeout.timeout_seconds=600,
      routing.http.desync_mitigation_mode=defensive
    alb.ingress.kubernetes.io/target-group-attributes: >-
      deregistration_delay.timeout_seconds=300,
      load_balancing.algorithm.type=least_outstanding_requests,
      load_balancing.algorithm.anomaly_mitigation=off
    alb.ingress.kubernetes.io/listener-attributes.HTTPS-443: >-
      routing.http.response.server.enabled=false,
      routing.http.response.strict_transport_security.header_value=max-age=31536000;includeSubDomains;preload;
```

### Gateway API

As an alternative to Ingress, the chart supports the [Kubernetes Gateway API](https://gateway-api.sigs.k8s.io/) by creating [HTTPRoute](https://gateway-api.sigs.k8s.io/api-types/httproute/) and optionally [Gateway](https://gateway-api.sigs.k8s.io/api-types/gateway/) resources.

The Gateway API separates infrastructure concerns (the `Gateway` resource, typically managed by platform teams) from application routing (the `HTTPRoute`, managed by this chart). Both `ingress` and `gateway` can be enabled simultaneously.

> [!NOTE]
> TLS termination in Gateway API is configured on the Gateway Listener, not on the HTTPRoute. This differs from Ingress, where TLS is specified per-Ingress resource.

Basic configuration (referencing an existing Gateway):

```yaml
gateway:
  enabled: true
  parentRefs:
    - name: my-gateway
      namespace: gateway-infra
      sectionName: https
  hostnames:
    - document-engine.example.com
```

With custom routing rules:

```yaml
gateway:
  enabled: true
  parentRefs:
    - name: my-gateway
  hostnames:
    - document-engine.example.com
  rules:
    - matches:
        - path:
            type: PathPrefix
            value: /api
    - matches:
        - path:
            type: PathPrefix
            value: /dashboard
```

Creating a Gateway resource alongside the HTTPRoute (the HTTPRoute auto-wires `parentRefs` when `gateway.gateway.enabled` is true and `parentRefs` is empty):

```yaml
gateway:
  enabled: true
  hostnames:
    - document-engine.example.com
  gateway:
    enabled: true
    gatewayClassName: my-gateway-class
    listeners:
      - name: https
        protocol: HTTPS
        port: 443
        tls:
          mode: Terminate
          certificateRefs:
            - name: my-cert
```

Additional HTTPRoutes (e.g., for the dashboard) can be created using `gateway.extraHTTPRoutes`, following the same pattern as `extraIngresses`.

#### AWS ALB Controller with Gateway API

The [AWS Load Balancer Controller](https://kubernetes-sigs.github.io/aws-load-balancer-controller/) supports Gateway API and allows managing ALBs through `Gateway` and `HTTPRoute` resources instead of Ingress annotations. Refer to the [Current Support](https://kubernetes-sigs.github.io/aws-load-balancer-controller/latest/guide/gateway/gateway/#current-support) matrix for minimum supported versions (for L7 `HTTPRoute`, use a release with `ALBGatewayAPI` support).

A `LoadBalancerConfiguration` CRD (from the ALB controller) is used to pass load balancer settings that were previously specified as Ingress annotations. For HTTPS listeners, configure certificates in `LoadBalancerConfiguration.spec.listenerConfigurations` (for example via `defaultCertificate`) instead of `certificateRefs` on the Gateway listener. Refer to the [ALB Gateway API documentation](https://kubernetes-sigs.github.io/aws-load-balancer-controller/latest/guide/gateway/gateway/) for full details.

```yaml
config:
  requestTimeoutSeconds: 180
  urlFetchTimeoutSeconds: 120
  generationTimeoutSeconds: 120
  workerTimeoutSeconds: 150
  readAnnotationBatchTimeoutSeconds: 120
terminationGracePeriodSeconds: 330
lifecycle:
  preStop:
    sleep:
      seconds: 305
gateway:
  enabled: true
  hostnames:
    - document-engine.example.com
  gateway:
    enabled: true
    gatewayClassName: amazon-alb
    listeners:
      - name: http
        protocol: HTTP
        port: 80
      - name: https
        protocol: HTTPS
        port: 443
    infrastructure:
      parametersRef:
        group: gateway.k8s.aws
        kind: LoadBalancerConfiguration
        name: document-engine-lbconfig
```

The `LoadBalancerConfiguration` resource is not managed by this chart and must be created separately:

```yaml
apiVersion: gateway.k8s.aws/v1beta1
kind: LoadBalancerConfiguration
metadata:
  name: document-engine-lbconfig
spec:
  scheme: internet-facing
  listenerConfigurations:
    - protocolPort: HTTPS:443
      defaultCertificate: arn:aws:acm:us-east-1:123456789012:certificate/abc-123
  loadBalancerAttributes:
    - key: routing.http2.enabled
      value: "true"
    - key: idle_timeout.timeout_seconds
      value: "600"
  targetGroupAttributes:
    - key: deregistration_delay.timeout_seconds
      value: "300"
    - key: load_balancing.algorithm.type
      value: least_outstanding_requests
  healthCheck:
    path: /healthcheck
    intervalSeconds: 5
    timeoutSeconds: 2
    healthyThresholdCount: 2
    successCodes: "200"
```

#### AWS VPC Lattice

[Amazon VPC Lattice](https://aws.amazon.com/vpc/lattice/) is a service-to-service networking layer. The [AWS Gateway API Controller](https://www.gateway-api-controller.eks.aws.dev/) implements Gateway API for VPC Lattice, using `amazon-vpc-lattice` as the GatewayClass.

> [!NOTE]
> VPC Lattice operates at the service network level and does not provision traditional load balancers. Some Gateway API fields (e.g., `addresses`, `infrastructure`) are not applicable.

```yaml
gateway:
  enabled: true
  hostnames:
    - document-engine.example.com
  gateway:
    enabled: true
    gatewayClassName: amazon-vpc-lattice
    listeners:
      - name: https
        protocol: HTTPS
        port: 443
        tls:
          mode: Terminate
          options:
            application-networking.k8s.aws/certificate-arn: arn:aws:acm:us-east-1:123456789012:certificate/abc-123
```

### CloudNativePG operator

A prerequisite is a running operator, which can be installed into namespace `cnpg-system` in a Kubernetes cluster like this:

```shell
helm repo add cnpg https://cloudnative-pg.github.io/charts
helm upgrade --install cnpg \
  --namespace cnpg-system --create-namespace \
  cnpg/cloudnative-pg
```

Then, a configuration subset to create a single node PostgreSQL database with hardcoded credentials and connect it to Document Engine:

```yaml
database:
  enabled: true
  postgres:
    host: "{{ .Release.Name }}-postgres-rw"
    database: document-engine
    username: postgres
    password: nutrientDocumentEngine
    adminUsername: postgres
    adminPassword: nutrientDocumentEngine
cloudNativePG:
  enabled: true
  operatorNamespace: cnpg-system
  operatorReleaseName: cloudnative-pg
  clusterSpec:
    instances: 1
    storage:
      size: 512Mi
      storageClass: standard
    enableSuperuserAccess: true
    bootstrap:
      initdb:
        database: nutrient
        owner: whatever
    logLevel: warning
  superuserSecret:
    create: true
    username: postgres
    password: nutrientDocumentEngine
  networkPolicy:
    enabled: true
```

Note:
* `cloudNativePG.clusterSpec` map, it propagates the content of a [Cluster resource `spec`](https://cloudnative-pg.io/documentation/current/cloudnative-pg.v1/#postgresql-cnpg-io-v1-ClusterSpec).
* `cloudNativePG.clusterSpec.storage` map, it sets the size and StorageClass name of the persistent volume.

## Values

### Document Engine License

| Key | Description | Default |
|-----|-------------|---------|
| [`documentEngineLicense`](./values.yaml#L5) | License information, see more in [our guide](https://www.nutrient.io/guides/document-engine/deployment/product-activation/) |  |
| [`documentEngineLicense.activationKey`](./values.yaml#L10) | Activation key for online activation (most common) or license key for offline activation. Results in `ACTIVATION_KEY` environment variable. | `""` |
| [`documentEngineLicense.externalSecret`](./values.yaml#L15) | Query existing secret for the activation key | [...](./values.yaml#L15) |

### API authentication

| Key | Description | Default |
|-----|-------------|---------|
| [`apiAuth`](./values.yaml#L28) | Document Engine API authentication |  |
| [`apiAuth.apiToken`](./values.yaml#L32) | `API_AUTH_TOKEN`, a universal secret with full access to the API,  should be long enough | `"secret"` |
| [`apiAuth.externalSecret`](./values.yaml#L57) | Use an external secret for API credentials |  |
| [`apiAuth.externalSecret.apiTokenKey`](./values.yaml#L64) | If external secret is enabled, but `apiTokenKey` is not set, the token will be retrieved from the `apiAuth.apiToken` value | `"API_AUTH_TOKEN"` |
| [`apiAuth.externalSecret.jwtAlgorithmKey`](./values.yaml#L68) | If external secret is enabled, but `jwtAlgorithmKey` is not set, the algorithm will be retrieved from the `apiAuth.jwt.algorithm` value | `"JWT_ALGORITHM"` |
| [`apiAuth.externalSecret.jwtPublicKeyKey`](./values.yaml#L72) | If external secret is enabled, but `jwtPublicKeyKey` is not set, the public key will be retrieved from the `apiAuth.jwt.publicKey` value | `"JWT_PUBLIC_KEY"` |
| [`apiAuth.externalSecret.name`](./values.yaml#L60) | External secret name | `""` |
| [`apiAuth.externalSecret.secretKeyBaseKey`](./values.yaml#L77) | If external secret is enabled, but `secretKeyBaseKey` is not set, the secret key base will be retrieved from the `apiAuth.secretKeyBase` value or generated automatically | `"SECRET_KEY_BASE"` |
| [`apiAuth.jwt`](./values.yaml#L36) | JSON Web Token (JWT) settings | [...](./values.yaml#L36) |
| [`apiAuth.jwt.algorithm`](./values.yaml#L47) | `JWT_ALGORITHM` Supported algorithms: `RS256`, `RS512`, `ES256`, `ES512`. See RFC 7518 for details about specific algorithms. | `"RS256"` |
| [`apiAuth.jwt.enabled`](./values.yaml#L39) | Enable JWT | `false` |
| [`apiAuth.jwt.publicKey`](./values.yaml#L42) | `JWT_PUBLIC_KEY` | `"none"` |
| [`apiAuth.secretKeyBase`](./values.yaml#L53) | A string used as the base key for deriving secret keys for the purposes of authentication. Choose a sufficiently long random string for this option. To generate a random string, use: `openssl rand -hex 256`. This will set `SECRET_KEY_BASE` environment variable. | `""` |

### Configuration options

| Key | Description | Default |
|-----|-------------|---------|
| [`config`](./values.yaml#L82) | General configuration, see more in [our guide](https://www.nutrient.io/guides/document-engine/configuration/options/) |  |
| [`config.allowDocumentGeneration`](./values.yaml#L198) | `ALLOW_DOCUMENT_GENERATION` | `true` |
| [`config.allowDocumentUploads`](./values.yaml#L190) | `ALLOW_DOCUMENT_UPLOADS` | `true` |
| [`config.allowRemoteAssetsInGeneration`](./values.yaml#L201) | `ALLOW_REMOTE_ASSETS_IN_GENERATION` | `true` |
| [`config.allowRemoteDocuments`](./values.yaml#L195) | `ALLOW_REMOTE_DOCUMENTS` — remote sources new documents may be created from: `true` allows URLs only, `false` allows none, or a comma-separated list of `url`, `s3` and `azure`, for example `url,s3`. A list needs a Document Engine release that supports it; earlier releases accept only `true` or `false` and won't start with a list. | `true` |
| [`config.asyncAdmissionQueueLimits`](./values.yaml#L162) | `ASYNC_ADMISSION_QUEUE_LIMITS` — optional comma-separated queue limits, for example `default=100`. Missing queues are unlimited. | `none` |
| [`config.asyncAdmissionQueues`](./values.yaml#L157) | `ASYNC_ADMISSION_QUEUES` — comma-separated async queues accepted by this node. Set to an empty string to reject async operation admission. | `"default"` |
| [`config.asyncJobEncryption`](./values.yaml#L171) | Async job metadata encryption settings. | [...](./values.yaml#L171) |
| [`config.asyncJobEncryption.externalSecret`](./values.yaml#L181) | Use an external secret for `ASYNC_JOB_ENCRYPTION_KEYS` | [...](./values.yaml#L181) |
| [`config.asyncJobEncryption.externalSecret.key`](./values.yaml#L187) | Secret key name for the async job encryption keyring | `"ASYNC_JOB_ENCRYPTION_KEYS"` |
| [`config.asyncJobEncryption.externalSecret.name`](./values.yaml#L184) | External secret name | `""` |
| [`config.asyncJobEncryption.keys`](./values.yaml#L176) | `ASYNC_JOB_ENCRYPTION_KEYS` — comma-separated `key_id:base64_key[:current]` entries for encrypting async job metadata. Required for async Build API requests with remote URLs or PDF passwords. | `none` |
| [`config.asyncJobMaxRetries`](./values.yaml#L150) | `ASYNC_JOB_MAX_RETRIES` | `2` |
| [`config.asyncJobRetryBackoffSeconds`](./values.yaml#L153) | `ASYNC_JOB_RETRY_BACKOFF_SECONDS` | `15` |
| [`config.asyncJobTimeoutSeconds`](./values.yaml#L147) | `ASYNC_JOB_TIMEOUT` in seconds | `600` |
| [`config.asyncJobsMetadataTtlSeconds`](./values.yaml#L144) | `ASYNC_JOBS_METADATA_TTL` in seconds. Must be greater than or equal to `config.asyncJobsTtlSeconds`. | `604800` |
| [`config.asyncJobsTtlSeconds`](./values.yaml#L141) | `ASYNC_JOBS_TTL` | `172800` |
| [`config.asyncWorkerQueues`](./values.yaml#L166) | `ASYNC_WORKER_QUEUES` — comma-separated async worker queues with concurrency, for example `default=5`. Set to an empty string to make this node skip async background work. | `"default=5"` |
| [`config.automaticLinkExtraction`](./values.yaml#L207) | `AUTOMATIC_LINK_EXTRACTION` | `false` |
| [`config.batchRender`](./values.yaml#L126) | Batch render request settings. | [...](./values.yaml#L126) |
| [`config.batchRender.maxConcurrency`](./values.yaml#L129) | `BATCH_RENDER_MAX_CONCURRENCY` | `4` |
| [`config.batchRender.maxPages`](./values.yaml#L132) | `BATCH_RENDER_MAX_PAGES` | `500` |
| [`config.batchRender.pageTimeoutSeconds`](./values.yaml#L135) | `BATCH_RENDER_PAGE_TIMEOUT_MS` in seconds | `120` |
| [`config.daemonReadTimeoutSeconds`](./values.yaml#L100) | `PSPDFKITD_READ_TIMEOUT` in seconds | `120` |
| [`config.daemonWriteTimeoutSeconds`](./values.yaml#L103) | `PSPDFKITD_WRITE_TIMEOUT` in seconds | `10` |
| [`config.generationTimeoutSeconds`](./values.yaml#L106) | `PDF_GENERATION_TIMEOUT` in seconds | `20` |
| [`config.hoard`](./values.yaml#L260) | Hoard — internal caching service parameters | [...](./values.yaml#L260) |
| [`config.hoard.maxSizeMegaBytes`](./values.yaml#L263) | `HOARD_MAX_SIZE` — maximum size in millions of bytes | `100` |
| [`config.http2SharedRendering`](./values.yaml#L272) | Optimised rendering relying on HTTP/2 | [...](./values.yaml#L272) |
| [`config.http2SharedRendering.enabled`](./values.yaml#L275) | `HTTP2_SHARED_RENDERING_PROCESS_ENABLE` — enable shared rendering processes | `false` |
| [`config.ignoreInvalidAnnotations`](./values.yaml#L204) | `IGNORE_INVALID_ANNOTATIONS` | `true` |
| [`config.instantPermissionAwareLongPoll`](./values.yaml#L214) | `INSTANT_PERMISSION_AWARE_LONG_POLL` — keep Instant long-poll requests waiting when only records hidden by collaboration permissions change. Hidden changes are delivered with the next visible change or at the request timeout, so group changes that revoke visibility can reach clients late. | `false` |
| [`config.maxUploadSizeMegaBytes`](./values.yaml#L138) | `MAX_UPLOAD_SIZE_BYTES` in megabytes | `950` |
| [`config.minSearchQueryLength`](./values.yaml#L210) | `MIN_SEARCH_QUERY_LENGTH` | `3` |
| [`config.port`](./values.yaml#L293) | `PORT` for the Document Engine API | `5000` |
| [`config.proxy`](./values.yaml#L288) | Proxy settings, `HTTP_PROXY` and `HTTPS_PROXY` | `{"http":"","https":""}` |
| [`config.readAnnotationBatchTimeoutSeconds`](./values.yaml#L121) | `READ_ANNOTATION_BATCH_TIMEOUT` in seconds | `20` |
| [`config.remoteUrlFetch`](./values.yaml#L219) | Customer-controlled remote URL fetch policy. | [...](./values.yaml#L219) |
| [`config.remoteUrlFetch.allowEmbeddedCredentials`](./values.yaml#L233) | `REMOTE_URL_FETCH_ALLOW_EMBEDDED_CREDENTIALS` | `false` |
| [`config.remoteUrlFetch.allowedCidrs`](./values.yaml#L230) | `REMOTE_URL_FETCH_ALLOWED_CIDRS` — comma-separated CIDR ranges. | `none` |
| [`config.remoteUrlFetch.allowedHosts`](./values.yaml#L226) | `REMOTE_URL_FETCH_ALLOWED_HOSTS` — comma-separated DNS hostnames or wildcard DNS patterns. | `none` |
| [`config.remoteUrlFetch.policy`](./values.yaml#L222) | `REMOTE_URL_FETCH_POLICY` | `"public_only"` |
| [`config.replaceSecretsFromEnv`](./values.yaml#L298) | `REPLACE_SECRETS_FROM_ENV` — whether to consider environment variables, values and secrets for `JWT_PUBLIC_KEY`, `SECRET_KEY_BASE` and `DASHBOARD_PASSWORD` | `true` |
| [`config.requestTimeoutSeconds`](./values.yaml#L88) | Full request timeout in seconds (`SERVER_REQUEST_TIMEOUT`), for every request. Not set by default, so Document Engine uses its own defaults: 60 seconds, and from 1.22.0 on 600 seconds for Data Extraction requests. Timeouts of an ingress, gateway or load balancer in front of Document Engine should be longer. Should be smaller than `terminationGracePeriodSeconds`, so a request cannot still be running when Kubernetes sends `SIGKILL`. | `nil` |
| [`config.search`](./values.yaml#L238) | Full-text search settings. | [...](./values.yaml#L238) |
| [`config.search.ftsBuildOnWrite`](./values.yaml#L250) | `SEARCH_FTS_BUILD_ON_WRITE` | `false` |
| [`config.search.ftsEnabled`](./values.yaml#L241) | `SEARCH_FTS_ENABLED` | `false` |
| [`config.search.ftsEnrichment`](./values.yaml#L244) | `SEARCH_FTS_ENRICHMENT` | `"daemon"` |
| [`config.search.maxGlyphSidecarPageBytes`](./values.yaml#L247) | `SEARCH_MAX_GLYPH_SIDECAR_PAGE_BYTES` | `2000000` |
| [`config.tileMaxScale`](./values.yaml#L255) | `TILE_MAX_SCALE` — maximum allowed tile scale, calculated as requested tile size divided by actual page size. Must be greater than 1. When unset, no limit is enforced. | `unlimited` |
| [`config.trustedProxies`](./values.yaml#L285) | `TRUSTED_PROXIES` — comma-separated list of IP addresses or IP address ranges of trusted proxies. Setting to `default` will use private IP ranges. | `"default"` |
| [`config.urlFetchPoolSize`](./values.yaml#L112) | `DOWNLOADER_WORKER_POOL_SIZE`. How many documents are fetched from a remote URL at once, per pod. | `16` |
| [`config.urlFetchQueueMaxSize`](./values.yaml#L118) | `DOWNLOADER_BROKER_CLIENT_QUEUE_MAX_SIZE`. How many remote fetches may wait for a free slot at once. Once the queue is full, further requests are rejected immediately instead of waiting. | `128` |
| [`config.urlFetchQueueTimeoutSeconds`](./values.yaml#L115) | `DOWNLOADER_BROKER_CLIENT_QUEUE_TIMEOUT` in seconds. How long a remote fetch waits for a free slot before it is rejected. A Build API request is rejected with `503`. Should not be greater than `config.requestTimeoutSeconds`. | `5` |
| [`config.urlFetchTimeoutSeconds`](./values.yaml#L109) | `REMOTE_URL_FETCH_TIMEOUT` in seconds | `5` |
| [`config.workerPoolMaxRestarts`](./values.yaml#L94) | Maximum number of restarts (`PSPDFKIT_WORKER_POOL_MAX_RESTARTS`) before supervisor starts throttling them. | `20` |
| [`config.workerPoolMaxSeconds`](./values.yaml#L97) | Time window in which the supervisor monitors the number of restarts (`PSPDFKIT_WORKER_POOL_MAX_SECONDS`). | `60` |
| [`config.workerPoolSize`](./values.yaml#L85) | `PSPDFKIT_WORKER_POOL_SIZE` | `16` |
| [`config.workerTimeoutSeconds`](./values.yaml#L91) | Document processing timeout in seconds (`PSPDFKIT_WORKER_TIMEOUT`). Should not be greater than `config.requestTimeoutSeconds`. | `60` |

### Certificate trust

| Key | Description | Default |
|-----|-------------|---------|
| [`certificateTrust`](./values.yaml#L303) | [Certificate trust](https://www.nutrient.io/guides/document-engine/configuration/certificate-trust/) |  |
| [`certificateTrust.customCertificates`](./values.yaml#L316) | ConfigMap and Secret references for trust configuration, stored in `/certificate-stores-custom` | `[]` |
| [`certificateTrust.digitalSignatures`](./values.yaml#L307) | CAs for digital signatures (`/certificate-stores/`) from ConfigMap and Secret resources. | `[]` |
| [`certificateTrust.downloaderTrustFileName`](./values.yaml#L326) | Override `DOWNLOADER_CERT_FILE_PATH` to set HTTP client trust. If empty, defaults to  Mozilla's CA bundle. | `""` |

### Database

| Key | Description | Default |
|-----|-------------|---------|
| [`database`](./values.yaml#L331) | Database |  |
| [`database.connections`](./values.yaml#L340) | `DATABASE_CONNECTIONS` | `20` |
| [`database.enabled`](./values.yaml#L334) | Persistent storage enabled | `true` |
| [`database.engine`](./values.yaml#L337) | Database engine: only `postgres` is currently supported | `"postgres"` |
| [`database.migrationJob`](./values.yaml#L409) | Database migration jobs. | [...](./values.yaml#L409) |
| [`database.migrationJob.enabled`](./values.yaml#L412) | It `true`, results in `ENABLE_DATABASE_MIGRATIONS=false` in the main Document Engine container | `false` |
| [`database.migrationJob.serviceAccount.annotations`](./values.yaml#L424) | Annotations of the job's service account, such as its cloud identity | `{}` |
| [`database.migrationJob.serviceAccount.name`](./values.yaml#L421) | Service account of the job, required with `username`. The chart creates it when the top-level `serviceAccount.create` is `true` | `""` |
| [`database.migrationJob.username`](./values.yaml#L416) | PostgreSQL role for migrations, with `auth: azure` or `auth: aws`. Empty: the job uses the application's role and service account | `""` |
| [`database.postgres`](./values.yaml#L345) | PostgreSQL database settings | [...](./values.yaml#L345) |
| [`database.postgres.adminPassword`](./values.yaml#L371) | `PG_ADMIN_PASSWORD` | `"despair"` |
| [`database.postgres.adminUsername`](./values.yaml#L368) | `PG_ADMIN_USER` | `"postgres"` |
| [`database.postgres.auth`](./values.yaml#L359) | How Document Engine signs in (`PGAUTH`): `password`, `azure` (Microsoft Entra ID) or `aws` (IAM). `azure` and `aws` use no password and always turn on TLS. See [PostgreSQL without a password](#postgresql-without-a-password) | `"password"` |
| [`database.postgres.database`](./values.yaml#L354) | `PGDATABASE` | `"document-engine"` |
| [`database.postgres.externalAdminSecretName`](./values.yaml#L380) | External secret for administrative database credentials, used for migrations with `auth: password`: `PG_ADMIN_USER` and `PG_ADMIN_PASSWORD` | `""` |
| [`database.postgres.externalSecretName`](./values.yaml#L376) | Use external secret for database credentials. `PGUSER` must be provided, and `PGPASSWORD` with `auth: password`, and, if not defined: `PGDATABASE`, `PGHOST`, `PGPORT`, `PGSSL` | `""` |
| [`database.postgres.host`](./values.yaml#L348) | `PGHOST`, if not set, and `cloudNativePG.enabled`, will rely on the Cluster | `""` |
| [`database.postgres.password`](./values.yaml#L365) | `PGPASSWORD` | `"despair"` |
| [`database.postgres.port`](./values.yaml#L351) | `PGPORT` | `5432` |
| [`database.postgres.tls`](./values.yaml#L385) | TLS settings | [...](./values.yaml#L385) |
| [`database.postgres.tls.commonName`](./values.yaml#L398) | Common name for the certificate (`PGSSL_CERT_COMMON_NAME`), defaults to `PGHOST` value | `""` |
| [`database.postgres.tls.enabled`](./values.yaml#L388) | Enable TLS (`PGSSL`) | `false` |
| [`database.postgres.tls.hostVerify`](./values.yaml#L394) | Negated `PGSSL_DISABLE_HOSTNAME_VERIFY` | `true` |
| [`database.postgres.tls.trustBundle`](./values.yaml#L402) | Trust bundle for PostgreSQL, sets `PGSSL_CA_CERTS`, mutually exclusive with `trustFileName` and takes precedence | `""` |
| [`database.postgres.tls.trustFileName`](./values.yaml#L405) | Path from `certificateTrust.customCertificates`, wraps around `PGSSL_CA_CERT_PATH` | `""` |
| [`database.postgres.tls.verify`](./values.yaml#L391) | Negated `PGSSL_DISABLE_VERIFY` | `true` |
| [`database.postgres.username`](./values.yaml#L362) | `PGUSER` | `"postgres"` |

### Document lifecycle

| Key | Description | Default |
|-----|-------------|---------|
| [`documentLifecycle`](./values.yaml#L437) | Document lifecycle management |  |
| [`documentLifecycle.bulkDocumentDeletionEnabled`](./values.yaml#L440) | `ENABLE_BULK_DOCUMENT_DELETION`: enable `/api/async/delete_documents` API endpoint | `false` |
| [`documentLifecycle.expirationJob`](./values.yaml#L444) | Regular job to remove documents from the database, requires `documentLifecycle.bulkDocumentDeletionEnabled` to be `true` | [...](./values.yaml#L444) |
| [`documentLifecycle.expirationJob.deletionPrefix`](./values.yaml#L457) | Only delete documents with IDs beginning with this prefix. Leave empty to delete all documents matching the time filter. | `"ephemeral"` |
| [`documentLifecycle.expirationJob.enabled`](./values.yaml#L447) | Enable the document expiration job | `false` |
| [`documentLifecycle.expirationJob.keepHours`](./values.yaml#L453) | Documents TTL in hours | `24` |
| [`documentLifecycle.expirationJob.schedule`](./values.yaml#L450) | Expiration job schedule in cron format | `"13 * * * *"` |
| [`documentLifecycle.expirationJob.serviceAccountName`](./values.yaml#L468) | Service account name to specify for the expiration jobs | `""` |

### Asset storage

| Key | Description | Default |
|-----|-------------|---------|
| [`assetStorage`](./values.yaml#L479) | Everything about storing and caching assets |  |
| [`assetStorage.azure`](./values.yaml#L551) | Azure blob storage settings, in case `assetStorage.backendType` is set to `azure` | [...](./values.yaml#L551) |
| [`assetStorage.azure.clientCertificatePath`](./values.yaml#L589) | `AZURE_CLIENT_CERTIFICATE_PATH`: PEM file with the service principal's certificate and its unencrypted RSA private key. Mount it from a Kubernetes Secret with `extraVolumes` and `extraVolumeMounts`. Not with `clientSecret`. Needs Document Engine 1.22.0 or later. | `""` |
| [`assetStorage.azure.clientId`](./values.yaml#L581) | `AZURE_CLIENT_ID`: client ID of the service principal, or of the user-assigned managed identity to use. Needs Document Engine 1.22.0 or later. Leave empty with AKS workload identity: the webhook sets it, and its value wins over this one. | `""` |
| [`assetStorage.azure.clientSecret`](./values.yaml#L585) | `AZURE_CLIENT_SECRET`: client secret of the service principal, stored in the chart Secret. Not with `clientCertificatePath`. Needs Document Engine 1.22.0 or later. | `""` |
| [`assetStorage.azure.container`](./values.yaml#L562) | `AZURE_STORAGE_DEFAULT_CONTAINER` | `""` |
| [`assetStorage.azure.tenantId`](./values.yaml#L576) | `AZURE_TENANT_ID`: Microsoft Entra tenant of the service principal that reads and writes assets. A service principal needs `tenantId`, `clientId`, and one of `clientSecret` or `clientCertificatePath`. Needs Document Engine 1.22.0 or later. Leave empty with AKS workload identity: the webhook sets it. | `""` |
| [`assetStorage.backendFallback`](./values.yaml#L498) | Asset storage fallback settings | [...](./values.yaml#L498) |
| [`assetStorage.backendFallback.enabled`](./values.yaml#L501) | `ENABLE_ASSET_STORAGE_FALLBACK` | `false` |
| [`assetStorage.backendFallback.enabledAzure`](./values.yaml#L510) | `ENABLE_ASSET_STORAGE_FALLBACK_AZURE` | `false` |
| [`assetStorage.backendFallback.enabledPostgres`](./values.yaml#L504) | `ENABLE_ASSET_STORAGE_FALLBACK_POSTGRES` | `false` |
| [`assetStorage.backendFallback.enabledS3`](./values.yaml#L507) | `ENABLE_ASSET_STORAGE_FALLBACK_S3` | `false` |
| [`assetStorage.backendType`](./values.yaml#L491) | Asset storage backend is only available if `database.enabled` is `true` Sets `ASSET_STORAGE_BACKEND`: `built-in`, `s3` or `azure` | `"built-in"` |
| [`assetStorage.fileUploadTimeoutSeconds`](./values.yaml#L494) | `FILE_UPLOAD_TIMEOUT_MS` in seconds | `30` |
| [`assetStorage.localCacheSizeMegabytes`](./values.yaml#L483) | Sets local asset storage value in megabytes Results in `ASSET_STORAGE_CACHE_SIZE` (in bytes) | `2000` |
| [`assetStorage.localCacheTimeoutSeconds`](./values.yaml#L487) | Sets local asset storage cache timeout in seconds Results in `ASSET_STORAGE_CACHE_TIMEOUT` (in milliseconds) | `5` |
| [`assetStorage.redis`](./values.yaml#L599) | Redis settings for caching and prerendering | [...](./values.yaml#L599) |
| [`assetStorage.redis.database`](./values.yaml#L617) | `REDIS_DATABASE` | `""` |
| [`assetStorage.redis.enabled`](./values.yaml#L602) | `USE_REDIS_CACHE` | `false` |
| [`assetStorage.redis.externalSecretName`](./values.yaml#L654) | External secret name. Must contain `REDIS_USERNAME` and `REDIS_PASSWORD` if they are needed, and _may_ set other values | `""` |
| [`assetStorage.redis.host`](./values.yaml#L611) | `REDIS_HOST` | `"{{ .Release.Name }}-redis-master"` |
| [`assetStorage.redis.password`](./values.yaml#L643) | `REDIS_PASSWORD` | `""` |
| [`assetStorage.redis.port`](./values.yaml#L614) | `REDIS_PORT` | `6379` |
| [`assetStorage.redis.sentinel`](./values.yaml#L622) | Redis Sentinel | [...](./values.yaml#L622) |
| [`assetStorage.redis.tls`](./values.yaml#L647) | TLS settings |  |
| [`assetStorage.redis.tls.enabled`](./values.yaml#L650) | Enable TLS (`REDIS_SSL`) | `false` |
| [`assetStorage.redis.ttlSeconds`](./values.yaml#L608) | `REDIS_TTL` Time to live in seconds | `86400` |
| [`assetStorage.redis.useTtl`](./values.yaml#L605) | `USE_REDIS_TTL_FOR_PRERENDERING` | `true` |
| [`assetStorage.redis.username`](./values.yaml#L640) | `REDIS_USERNAME` | `""` |
| [`assetStorage.s3`](./values.yaml#L514) | S3 backend storage settings, in case `assetStorage.backendType` is set to `s3 | [...](./values.yaml#L514) |
| [`assetStorage.s3.bucket`](./values.yaml#L525) | `ASSET_STORAGE_S3_BUCKET` | `"document-engine-assets"` |
| [`assetStorage.s3.region`](./values.yaml#L528) | `ASSET_STORAGE_S3_REGION` | `"us-east-1"` |

### Statefulness

| Key | Description | Default |
|-----|-------------|---------|
| [`persistence`](./values.yaml#L755) | Persistent storage settings for StatefulSet pods. Only used when `workloadType` is `StatefulSet`. | [...](./values.yaml#L755) |
| [`persistence.accessModes`](./values.yaml#L761) | PVC access modes | `["ReadWriteOnce"]` |
| [`persistence.annotations`](./values.yaml#L771) | Annotations for each PVC | `{}` |
| [`persistence.mountPath`](./values.yaml#L768) | Mount path inside the container | `"/srv/pspdfkit/assets"` |
| [`persistence.selectorLabels`](./values.yaml#L774) | Selector labels for PVCs | `{}` |
| [`persistence.size`](./values.yaml#L765) | PVC storage size | `"10Gi"` |
| [`persistence.storageClassName`](./values.yaml#L758) | Storage class for PVCs. Empty string uses cluster default. | `"standard"` |
| [`podManagementPolicy`](./values.yaml#L749) | Pod management policy for StatefulSet: `OrderedReady` or `Parallel`. Only used when `workloadType` is `StatefulSet`. | `"OrderedReady"` |
| [`workloadType`](./values.yaml#L744) | Workload type: `Deployment` or `StatefulSet`. When `StatefulSet`, persistent storage is provisioned per pod via volumeClaimTemplates. **Note:** Switching an existing release from Deployment to StatefulSet requires deleting the existing Deployment first, as Kubernetes cannot change a resource kind in-place. | `"Deployment"` |

### Digital signatures

| Key | Description | Default |
|-----|-------------|---------|
| [`documentSigningService`](./values.yaml#L779) | Signing service parameters |  |
| [`documentSigningService.cadesLevel`](./values.yaml#L805) | `DIGITAL_SIGNATURE_CADES_LEVEL` | `"b-lt"` |
| [`documentSigningService.certificateCheckTime`](./values.yaml#L808) | `DIGITAL_SIGNATURE_CERTIFICATE_CHECK_TIME` | `"current_time"` |
| [`documentSigningService.defaultSignatureLocation`](./values.yaml#L799) | `DEFAULT_SIGNATURE_LOCATION` | `"Head Quarters"` |
| [`documentSigningService.defaultSignatureReason`](./values.yaml#L795) | `DEFAULT_SIGNATURE_REASON` | `"approved"` |
| [`documentSigningService.defaultSignerName`](./values.yaml#L791) | `DEFAULT_SIGNER_NAME` | `"John Doe"` |
| [`documentSigningService.enabled`](./values.yaml#L782) | Enable signing service integration | `false` |
| [`documentSigningService.hashAlgorithm`](./values.yaml#L802) | `DIGITAL_SIGNATURE_HASH_ALGORITHM` | `"sha512"` |
| [`documentSigningService.timeoutSeconds`](./values.yaml#L788) | `SIGNING_SERVICE_TIMEOUT` in seconds | `10` |
| [`documentSigningService.timestampAuthority`](./values.yaml#L812) | Timestamp Authority (TSA) settings | [...](./values.yaml#L812) |
| [`documentSigningService.timestampAuthority.url`](./values.yaml#L815) | `TIMESTAMP_AUTHORITY_URL` | `"https://freetsa.org/"` |
| [`documentSigningService.url`](./values.yaml#L785) | `SIGNING_SERVICE_URL` | `"https://signing-thing.local/sign"` |

### Document conversion

| Key | Description | Default |
|-----|-------------|---------|
| [`documentConversion`](./values.yaml#L828) | Document conversion parameters |  |
| [`documentConversion.spreadsheetMaxContentHeightMm`](./values.yaml#L832) | Maximal spreadsheet content height in millimetres (`SPREADSHEET_MAX_CONTENT_HEIGHT_MM`). Defaults to `0` for unlimited height. | `0` |
| [`documentConversion.spreadsheetMaxContentWidthMm`](./values.yaml#L836) | Maximal spreadsheet content width in millimetres (`SPREADSHEET_MAX_CONTENT_WIDTH_MM`). Defaults to `0` for unlimited width. | `0` |

### Clustering

| Key | Description | Default |
|-----|-------------|---------|
| [`clustering`](./values.yaml#L841) | Clustering settings |  |
| [`clustering.enabled`](./values.yaml#L844) | `CLUSTERING_ENABLED`, enable clustering, only works when `replicaCount` is greater than 1 | `false` |
| [`clustering.method`](./values.yaml#L847) | `CLUSTERING_METHOD`, only `kubernetes_dns` is currently supported | `"kubernetes_dns"` |

### Document Authoring

| Key | Description | Default |
|-----|-------------|---------|
| [`documentAuthoring`](./values.yaml#L861) | Editable DOCX and XLSX documents using Nutrient Document Authoring. When enabled, Document Engine runs Document Authoring's Node processes in its container: one collaboration process and a pool of job workers. Size the container's memory for them: `collabMaxMemoryBytes` plus `jobs.poolSize` times `jobs.maxMemoryBytes`, on top of what Document Engine needs. With more than one replica, turn on `clustering` or route requests by the document ID in the path. |  |
| [`documentAuthoring.collabMaxMemoryBytes`](./values.yaml#L876) | `DOCUMENT_AUTHORING_COLLAB_MAX_MEMORY_BYTES`, resident memory in bytes above which the collaboration process restarts | `1073741824` |
| [`documentAuthoring.enabled`](./values.yaml#L864) | `DOCUMENT_AUTHORING_ENABLED`, turn on editable documents and start the Node processes | `false` |
| [`documentAuthoring.jobs`](./values.yaml#L880) | Job workers, which import and export documents |  |
| [`documentAuthoring.jobs.maxMemoryBytes`](./values.yaml#L892) | `DOCUMENT_AUTHORING_JOBS_MAX_MEMORY_BYTES`, resident memory in bytes above which a job worker restarts and its job fails | `2147483648` |
| [`documentAuthoring.jobs.poolSize`](./values.yaml#L883) | `DOCUMENT_AUTHORING_JOBS_POOL_SIZE`, number of job workers, each using one CPU core | `1` |
| [`documentAuthoring.jobs.queueLimit`](./values.yaml#L886) | `DOCUMENT_AUTHORING_JOBS_QUEUE_LIMIT`, imports and exports that can wait for a job worker before new ones are refused | `128` |
| [`documentAuthoring.jobs.timeoutMs`](./values.yaml#L889) | `DOCUMENT_AUTHORING_JOB_TIMEOUT`, milliseconds an import or export can take, including time waiting for a job worker | `60000` |
| [`documentAuthoring.maxStateBytes`](./values.yaml#L873) | `DOCUMENT_AUTHORING_MAX_STATE_BYTES`, the largest size in bytes of one layer of an editable document. Keep this at most a fiftieth of `collabMaxMemoryBytes`. | `20971520` |
| [`documentAuthoring.writeIntervalMs`](./values.yaml#L869) | `DOCUMENT_AUTHORING_WRITE_INTERVAL`, milliseconds between database commits of a document's edits. With `0`, every edit is committed before it is acknowledged, so no acknowledged edit is lost. Above `0`, edits are committed once per interval, and uncommitted edits can be lost if Document Engine stops or crashes. | `0` |

### Remote sources

| Key | Description | Default |
|-----|-------------|---------|
| [`remoteSources`](./values.yaml#L664) | Credentials and endpoints for remote sources: documents that Document Engine reads from an S3 bucket or an Azure Blob container when they are created. `config.allowRemoteDocuments` must list the source, for example `url,s3,azure`: `true` allows URLs only. Needs Document Engine 1.22.0 or later. Without these values, Document Engine reads remote sources with its own cloud identity, for example IRSA, EKS Pod Identity or AKS workload identity, or with asset storage's Azure service principal if there is one. |  |
| [`remoteSources.azure`](./values.yaml#L710) | Azure remote source. Set an account name and key, or a service principal (`tenantId`, `clientId`, and `clientSecret` or `clientCertificatePath`), or `clientId` alone to choose the platform identity. With nothing set, it uses asset storage's Microsoft Entra identity: its service principal if it has one, else the platform identity. That identity can read the asset container, so set a separate one here to keep callers away from the assets. Asset storage's account key, also the one in its connection string, is never used for it. |  |
| [`remoteSources.azure.accountKey`](./values.yaml#L717) | `REMOTE_SOURCE_AZURE_ACCOUNT_KEY` (Base64), stored in the chart Secret. Not with the service principal values. | `""` |
| [`remoteSources.azure.accountName`](./values.yaml#L714) | `REMOTE_SOURCE_AZURE_ACCOUNT_NAME`: storage account of `accountKey`. Set both or neither. With a key, Document Engine reads only this account. | `""` |
| [`remoteSources.azure.clientCertificatePath`](./values.yaml#L732) | `REMOTE_SOURCE_AZURE_CLIENT_CERTIFICATE_PATH`: PEM file with the service principal's certificate and its unencrypted RSA private key. Mount it from a Kubernetes Secret with `extraVolumes` and `extraVolumeMounts`. Not with `clientSecret`. | `""` |
| [`remoteSources.azure.clientId`](./values.yaml#L725) | `REMOTE_SOURCE_AZURE_CLIENT_ID`: client ID of the service principal. Alone, the client ID of the platform identity to use: a user-assigned managed identity, or with AKS workload identity another app registration that trusts the same service account. | `""` |
| [`remoteSources.azure.clientSecret`](./values.yaml#L728) | `REMOTE_SOURCE_AZURE_CLIENT_SECRET`, stored in the chart Secret. Not with `clientCertificatePath`. | `""` |
| [`remoteSources.azure.externalSecretName`](./values.yaml#L737) | External secret name. Must contain `REMOTE_SOURCE_AZURE_ACCOUNT_KEY` and `REMOTE_SOURCE_AZURE_CLIENT_SECRET` if they are needed, and _may_ set other values. When set, the chart Secret holds no Azure remote source secrets. | `""` |
| [`remoteSources.azure.tenantId`](./values.yaml#L720) | `REMOTE_SOURCE_AZURE_TENANT_ID`: Microsoft Entra tenant of the remote source's service principal. | `""` |
| [`remoteSources.s3`](./values.yaml#L668) | S3 remote source. Asset storage settings (`assetStorage.s3`) are never used for it. |  |
| [`remoteSources.s3.accessKeyId`](./values.yaml#L676) | `REMOTE_SOURCE_S3_ACCESS_KEY_ID`, stored in the chart Secret. Set both keys or neither: unless `externalSecretName` is set, the chart fails when only one is set. Without keys, Document Engine uses its own AWS identity. | `""` |
| [`remoteSources.s3.externalId`](./values.yaml#L697) | `REMOTE_SOURCE_S3_EXTERNAL_ID`: external ID that the trust policy of `roleArn` requires. Needs `roleArn`. | `""` |
| [`remoteSources.s3.externalSecretName`](./values.yaml#L702) | External secret name. Must contain `REMOTE_SOURCE_S3_ACCESS_KEY_ID` and `REMOTE_SOURCE_S3_SECRET_ACCESS_KEY` if they are needed, and _may_ set other values. When set, the chart Secret holds no S3 remote source keys. | `""` |
| [`remoteSources.s3.host`](./values.yaml#L683) | `REMOTE_SOURCE_S3_HOST`: host of an S3-compatible service. Needs the keys, and not `roleArn`. Empty: AWS S3 for the source's region. | `""` |
| [`remoteSources.s3.port`](./values.yaml#L686) | `REMOTE_SOURCE_S3_PORT`: port of `host`. Needs `host`. | `""` |
| [`remoteSources.s3.region`](./values.yaml#L672) | `REMOTE_SOURCE_S3_REGION`: region of a source that names none, and of the AWS STS endpoint for `roleArn`. Document Engine's default: `AWS_REGION`, else `us-east-1`. | `""` |
| [`remoteSources.s3.roleArn`](./values.yaml#L694) | `REMOTE_SOURCE_S3_ROLE_ARN`: AWS role to read sources with, assumed with the keys or Document Engine's own AWS identity. AWS S3 only: not with `host`. | `""` |
| [`remoteSources.s3.scheme`](./values.yaml#L690) | `REMOTE_SOURCE_S3_SCHEME`: `http://` or `https://` for `host`. Needs `host`. `http://` sends requests unencrypted. Document Engine's default: `https://`. | `""` |
| [`remoteSources.s3.secretAccessKey`](./values.yaml#L679) | `REMOTE_SOURCE_S3_SECRET_ACCESS_KEY`, stored in the chart Secret. | `""` |

### Dashboard

| Key | Description | Default |
|-----|-------------|---------|
| [`dashboard`](./values.yaml#L897) | Document Engine Dashboard settings |  |
| [`dashboard.auth`](./values.yaml#L917) | Dashboard authentication | [...](./values.yaml#L917) |
| [`dashboard.auth.externalSecret`](./values.yaml#L927) | Use an external secret for dashboard credentials | [...](./values.yaml#L927) |
| [`dashboard.auth.externalSecret.name`](./values.yaml#L930) | External secret name | `""` |
| [`dashboard.auth.externalSecret.passwordKey`](./values.yaml#L936) | Secret key name for the password | `"DASHBOARD_PASSWORD"` |
| [`dashboard.auth.externalSecret.usernameKey`](./values.yaml#L933) | Secret key name for the username | `"DASHBOARD_USERNAME"` |
| [`dashboard.auth.password`](./values.yaml#L923) | `DASHBOARD_PASSWORD` — will generate a random password if not set | `""` |
| [`dashboard.auth.username`](./values.yaml#L920) | `DASHBOARD_USERNAME` | `"admin"` |
| [`dashboard.enabled`](./values.yaml#L900) | Enable dashboard | `true` |
| [`dashboard.rateLimitingEnabled`](./values.yaml#L905) | `DASHBOARD_RATE_LIMITING_ENABLED` — enables rate limiting for dashboard authentication to prevent brute force attacks. When enabled, failed authentication attempts are tracked per IP address. | `true` |
| [`dashboard.rateLimitingMaxRequests`](./values.yaml#L909) | `DASHBOARD_RATE_LIMITING_MAX_REQUESTS` — maximum number of failed authentication attempts allowed per IP address within the time window before blocking. | `5` |
| [`dashboard.rateLimitingWindowMs`](./values.yaml#L913) | `DASHBOARD_RATE_LIMITING_WINDOW_MS` — time window in milliseconds for tracking failed authentication attempts. After this period, the counter resets. | `60000` |

### Environment

| Key | Description | Default |
|-----|-------------|---------|
| [`extraEnvFrom`](./values.yaml#L1132) | Extra environment variables from resources | `[]` |
| [`extraEnvs`](./values.yaml#L1129) | Extra environment variables | `[]` |
| [`extraVolumeMounts`](./values.yaml#L1138) | Additional volume mounts for Document Engine container | `[]` |
| [`extraVolumes`](./values.yaml#L1135) | Additional volumes | `[]` |
| [`image`](./values.yaml#L1088) | Image settings. If `image.tag` is empty, the chart uses the `nutrient.io/image-tag` annotation in `Chart.yaml`, else the chart `appVersion`. `helm show chart` shows both. | [...](./values.yaml#L1088) |
| [`imagePullSecrets`](./values.yaml#L1096) | Pull secrets | `[]` |
| [`initContainers`](./values.yaml#L1144) | Init containers | `[]` |
| [`podSecurityContext`](./values.yaml#L1115) | Pod security context | `{"fsGroup":999}` |
| [`securityContext`](./values.yaml#L1119) | Security context | `{}` |
| [`serviceAccount`](./values.yaml#L1108) | ServiceAccount | [...](./values.yaml#L1108) |
| [`sidecars`](./values.yaml#L1141) | Additional containers | `[]` |

### Metadata

| Key | Description | Default |
|-----|-------------|---------|
| [`deploymentAnnotations`](./values.yaml#L1154) | Workload annotations (`Deployment`/`StatefulSet`) | `{}` |
| [`deploymentExtraSelectorLabels`](./values.yaml#L1159) | Additional selector labels for the workload (`Deployment`/`StatefulSet`) **Note:** Kubernetes selectors are immutable. Changing this value after first install may require recreating the workload. | `{}` |
| [`fullnameOverride`](./values.yaml#L1103) | Release full name override | `""` |
| [`nameOverride`](./values.yaml#L1100) | Release name override | `""` |
| [`podAnnotations`](./values.yaml#L1151) | Pod annotations | `{}` |
| [`podLabels`](./values.yaml#L1148) | Pod labels | `{}` |

### Networking

| Key | Description | Default |
|-----|-------------|---------|
| [`envoySidecar`](./values.yaml#L1328) | Envoy sidecar for consistent hashing by document ID | [...](./values.yaml#L1328) |
| [`envoySidecar.adminPort`](./values.yaml#L1344) | Admin port for Envoy | `9901` |
| [`envoySidecar.enabled`](./values.yaml#L1331) | Enable Envoy sidecar for consistent hashing | `false` |
| [`envoySidecar.healthCheck`](./values.yaml#L1348) | Health check configuration for upstream cluster | [...](./values.yaml#L1348) |
| [`envoySidecar.healthCheck.healthyThreshold`](./values.yaml#L1360) | Healthy threshold | `2` |
| [`envoySidecar.healthCheck.interval`](./values.yaml#L1354) | Health check interval | `"10s"` |
| [`envoySidecar.healthCheck.timeout`](./values.yaml#L1351) | Health check timeout | `"5s"` |
| [`envoySidecar.healthCheck.unhealthyThreshold`](./values.yaml#L1357) | Unhealthy threshold | `2` |
| [`envoySidecar.image`](./values.yaml#L1335) | Envoy sidecar image configuration | [...](./values.yaml#L1335) |
| [`envoySidecar.port`](./values.yaml#L1341) | Port where Envoy sidecar listens | `8080` |
| [`envoySidecar.resources`](./values.yaml#L1364) | Resource limits for Envoy sidecar | [...](./values.yaml#L1364) |
| [`extraIngresses`](./values.yaml#L1219) | Additional ingresses, e.g. for the dashboard | [...](./values.yaml#L1219) |
| [`gateway`](./values.yaml#L1235) | Kubernetes [Gateway API](https://gateway-api.sigs.k8s.io/) | [...](./values.yaml#L1235) |
| [`gateway.annotations`](./values.yaml#L1241) | Annotations for the HTTPRoute resource | `{}` |
| [`gateway.enabled`](./values.yaml#L1238) | Enable Gateway API HTTPRoute | `false` |
| [`gateway.extraHTTPRoutes`](./values.yaml#L1309) | Additional HTTPRoutes, e.g. for the dashboard | [...](./values.yaml#L1309) |
| [`gateway.gateway`](./values.yaml#L1271) | Optional [Gateway](https://gateway-api.sigs.k8s.io/api-types/gateway/) resource. Most clusters have Gateways managed by platform teams; enable this only if you want the chart to create one. | [...](./values.yaml#L1271) |
| [`gateway.gateway.addresses`](./values.yaml#L1304) | Gateway [addresses](https://gateway-api.sigs.k8s.io/reference/spec/#gateway.networking.k8s.io/v1.GatewayAddress) | `[]` |
| [`gateway.gateway.annotations`](./values.yaml#L1280) | Annotations for the Gateway resource | `{}` |
| [`gateway.gateway.enabled`](./values.yaml#L1274) | Create a Gateway resource | `false` |
| [`gateway.gateway.gatewayClassName`](./values.yaml#L1277) | GatewayClass name (e.g. `amazon-vpc-lattice`, or a custom ALB class) | `""` |
| [`gateway.gateway.infrastructure`](./values.yaml#L1297) | [Infrastructure](https://gateway-api.sigs.k8s.io/reference/spec/#gateway.networking.k8s.io/v1.GatewayInfrastructure) parameters, e.g. `parametersRef` for AWS Load Balancer Controller | `{}` |
| [`gateway.gateway.labels`](./values.yaml#L1283) | Labels for the Gateway resource | `{}` |
| [`gateway.gateway.listeners`](./values.yaml#L1286) | Gateway [listeners](https://gateway-api.sigs.k8s.io/reference/spec/#gateway.networking.k8s.io/v1.Listener) | `[]` |
| [`gateway.hostnames`](./values.yaml#L1255) | Hostnames for the HTTPRoute | `[]` |
| [`gateway.labels`](./values.yaml#L1244) | Labels for the HTTPRoute resource | `{}` |
| [`gateway.parentRefs`](./values.yaml#L1249) | References to Gateway resources this route attaches to. When `gateway.gateway.enabled` is true and this is empty, the chart-created Gateway is used automatically. See [ParentRef](https://gateway-api.sigs.k8s.io/reference/spec/#gateway.networking.k8s.io/v1.ParentReference) | `[]` |
| [`gateway.rules`](./values.yaml#L1261) | HTTP routing rules. When empty, a default catch-all rule routing to the chart service is created. When rules are provided without `backendRefs`, the chart service is used as the default backend. | `[]` |
| [`ingress`](./values.yaml#L1184) | Ingress | [...](./values.yaml#L1184) |
| [`ingress.annotations`](./values.yaml#L1193) | Ingress annotations | `{}` |
| [`ingress.className`](./values.yaml#L1190) | Ingress class name | `""` |
| [`ingress.enabled`](./values.yaml#L1187) | Enable ingress | `false` |
| [`ingress.hosts`](./values.yaml#L1196) | Hosts | `[]` |
| [`ingress.tls`](./values.yaml#L1210) | Ingress TLS section | `[]` |
| [`networkPolicy`](./values.yaml#L1376) | [Network policy](https://kubernetes.io/docs/concepts/services-networking/network-policies/) | [...](./values.yaml#L1376) |
| [`networkPolicy.allowExternal`](./values.yaml#L1384) | Allow access from anywhere | `true` |
| [`networkPolicy.allowExternalEgress`](./values.yaml#L1408) | Allow the pod to access any range of port and all destinations. | `true` |
| [`networkPolicy.enabled`](./values.yaml#L1379) | Enable network policy | `true` |
| [`networkPolicy.extraEgress`](./values.yaml#L1411) | Extra egress rules | `[]` |
| [`networkPolicy.extraIngress`](./values.yaml#L1387) | Additional ingress rules | `[]` |
| [`networkPolicy.ingressMatchSelectorLabels`](./values.yaml#L1402) | Allow traffic from other namespaces | `[]` |
| [`service`](./values.yaml#L1164) | Service | [...](./values.yaml#L1164) |
| [`service.annotations`](./values.yaml#L1173) | Service annotations | `{}` |
| [`service.internalTrafficPolicy`](./values.yaml#L1176) | Service internal traffic policy | `"Cluster"` |
| [`service.port`](./values.yaml#L1170) | Service port — see also `config.port` | `5000` |
| [`service.trafficDistribution`](./values.yaml#L1179) | Service [traffic distribution policy](https://kubernetes.io/docs/concepts/services-networking/service/#traffic-distribution) | `nil` |
| [`service.type`](./values.yaml#L1167) | Service type | `"ClusterIP"` |

### Observability

| Key | Description | Default |
|-----|-------------|---------|
| [`observability`](./values.yaml#L941) | Observability settings |  |
| [`observability.log`](./values.yaml#L945) | Logs | [...](./values.yaml#L945) |
| [`observability.log.healthcheckLevel`](./values.yaml#L960) | `HEALTHCHECK_LOGLEVEL` — log level for health checks | `"debug"` |
| [`observability.log.level`](./values.yaml#L948) | `LOG_LEVEL` | `"info"` |
| [`observability.log.structured`](./values.yaml#L951) | `LOG_STRUCTURED` — enable structured logging in JSON format | `false` |
| [`observability.log.structuredFlatten`](./values.yaml#L957) | `LOG_STRUCTURED_FLATTEN` — when structured logging is enabled, emit `meta`, `location`, `exception`, and `extra` fields as top-level dotted fields (e.g. `meta.event`, `location.file`) instead of nested JSON. Useful for OpenTelemetry collector pipelines and log backends that index top-level attributes. Only applies when `observability.log.structured` is `true`. | `true` |
| [`observability.metrics`](./values.yaml#L995) | Metrics configuration | [...](./values.yaml#L995) |
| [`observability.metrics.customTags`](./values.yaml#L1001) | Global metrics tags for all exporters: `METRICS_CUSTOM_TAGS` | *generated* |
| [`observability.metrics.grafanaDashboard`](./values.yaml#L1043) | Grafana dashboard | [...](./values.yaml#L1043) |
| [`observability.metrics.grafanaDashboard.configMap`](./values.yaml#L1051) | ConfigMap parameters | [...](./values.yaml#L1051) |
| [`observability.metrics.grafanaDashboard.configMap.labels`](./values.yaml#L1054) | ConfigMap labels | `{"grafana_dashboard":"1"}` |
| [`observability.metrics.grafanaDashboard.enabled`](./values.yaml#L1047) | Enable Grafana dashboard. To work, requires Prometheus metrics enabled in `observability.metrics.prometheusEndpoint.enabled` | `false` |
| [`observability.metrics.grafanaDashboard.tags`](./values.yaml#L1064) | Dashboard tags | `["Nutrient","document-engine"]` |
| [`observability.metrics.grafanaDashboard.title`](./values.yaml#L1061) | Dashboard title | *generated* |
| [`observability.metrics.prometheusEndpoint`](./values.yaml#L1005) | Prometheus metrics endpoint settings | [...](./values.yaml#L1005) |
| [`observability.metrics.prometheusEndpoint.enabled`](./values.yaml#L1008) | Enable Prometheus metrics endpoint, `ENABLE_PROMETHEUS` | `false` |
| [`observability.metrics.prometheusEndpoint.port`](./values.yaml#L1011) | Port for the Prometheus metrics endpoint, `PROMETHEUS_PORT` | `10254` |
| [`observability.metrics.prometheusRule`](./values.yaml#L1035) | Prometheus [PrometheusRule](https://github.com/prometheus-operator/prometheus-operator/blob/main/Documentation/api.md#monitoring.coreos.com/v1.PrometheusRule) Requires `observability.metrics.prometheusEndpoint.enabled` to be `true` | [...](./values.yaml#L1035) |
| [`observability.metrics.serviceMonitor`](./values.yaml#L1020) | Prometheus [ServiceMonitor](https://github.com/prometheus-operator/prometheus-operator/blob/main/Documentation/api.md#monitoring.coreos.com/v1.ServiceMonitor) Requires `observability.metrics.prometheusEndpoint.enabled` to be `true` | [...](./values.yaml#L1020) |
| [`observability.metrics.statsd`](./values.yaml#L1070) | StatsD parameters | [...](./values.yaml#L1070) |
| [`observability.metrics.statsd.customTags`](./values.yaml#L1083) | StatsD custom tags, `STATSD_CUSTOM_TAGS` | `` |
| [`observability.metrics.statsd.port`](./values.yaml#L1079) | StatsD port, `STATSD_PORT` | `9125` |
| [`observability.opentelemetry`](./values.yaml#L964) | OpenTelemetry settings | [...](./values.yaml#L964) |
| [`observability.opentelemetry.enabled`](./values.yaml#L967) | Enable OpenTelemetry (`ENABLE_OPENTELEMETRY`), only tracing is currently supported | `false` |
| [`observability.opentelemetry.otelPropagators`](./values.yaml#L983) | `OTEL_PROPAGATORS`, propagators | `""` |
| [`observability.opentelemetry.otelResourceAttributes`](./values.yaml#L980) | `OTEL_RESOURCE_ATTRIBUTES`, resource attributes | `""` |
| [`observability.opentelemetry.otelServiceName`](./values.yaml#L977) | `OTEL_SERVICE_NAME`, service name | `""` |
| [`observability.opentelemetry.otelTracesSampler`](./values.yaml#L988) | `OTEL_TRACES_SAMPLER`, should normally not be touched to allow custom `parent_based` work, but something like `parentbased_traceidratio` may be considered | `""` |
| [`observability.opentelemetry.otelTracesSamplerArg`](./values.yaml#L991) | `OTEL_TRACES_SAMPLER_ARG`, argument for the sampler | `""` |
| [`observability.opentelemetry.otlpExporterEndpoint`](./values.yaml#L971) | https://opentelemetry.io/docs/specs/otel/configuration/sdk-environment-variables/ `OTEL_EXPORTER_OTLP_ENDPOINT`, if not set, defaults to `http://localhost:4317` | `""` |
| [`observability.opentelemetry.otlpExporterProtocol`](./values.yaml#L974) | `OTEL_EXPORTER_OTLP_PROTOCOL`, if not set, defaults to `grpc` | `""` |

### Data Extraction

| Key | Description | Default |
|-----|-------------|---------|
| [`modelCache`](./values.yaml#L1596) | Shared prepared Data Extraction models and a private cache for each replica. | [...](./values.yaml#L1596) |
| [`modelCache.accessModes`](./values.yaml#L1612) | Access modes for the prepared claim. Use ReadWriteMany for replicas on different nodes. | `["ReadWriteOnce"]` |
| [`modelCache.enabled`](./values.yaml#L1599) | Enable the shared model preparation Job with Document Engine 1.22.0 or later. | `false` |
| [`modelCache.profile`](./values.yaml#L1603) | Select CPU or GPU preparation and serving. @schema enum: [cpu, gpu] | `"cpu"` |
| [`modelCache.revision`](./values.yaml#L1616) | Change to prepare a new source if the contents of an external license Secret or mutable image tag change. | `""` |
| [`modelCache.size`](./values.yaml#L1606) | Capacity of the shared prepared claim and each private Pod cache. | `"27Gi"` |
| [`modelCache.storageClassName`](./values.yaml#L1609) | Leave empty to use the cluster default storage class. | `""` |

### Pod lifecycle

| Key | Description | Default |
|-----|-------------|---------|
| [`lifecycle`](./values.yaml#L1471) | [Lifecycle](https://kubernetes.io/docs/tasks/configure-pod-container/attach-handler-lifecycle-event/) | `map[]` |
| [`livenessProbe`](./values.yaml#L1441) | [Liveness probe](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/) | [...](./values.yaml#L1441) |
| [`readinessProbe`](./values.yaml#L1454) | [Readiness probe](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/) | [...](./values.yaml#L1454) |
| [`startupProbe`](./values.yaml#L1428) | [Startup probe](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/) | [...](./values.yaml#L1428) |
| [`terminationGracePeriodSeconds`](./values.yaml#L1467) | [Termination grace period](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/). How long Kubernetes waits after `SIGTERM` before `SIGKILL`. To let a long request finish, keep the pod out of rotation before `SIGTERM` using `lifecycle`, and size this above that delay. | `65` |

### Scheduling

| Key | Description | Default |
|-----|-------------|---------|
| [`affinity`](./values.yaml#L1529) | Node affinity | `{}` |
| [`autoscaling`](./values.yaml#L1479) | [Autoscaling](https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/) | [...](./values.yaml#L1479) |
| [`nodeSelector`](./values.yaml#L1526) | [Node selector](https://kubernetes.io/docs/concepts/scheduling-eviction/assign-pod-node/) | `{}` |
| [`podDisruptionBudget`](./values.yaml#L1519) | [Pod disruption budget](https://kubernetes.io/docs/tasks/run-application/configure-pdb/) | [...](./values.yaml#L1519) |
| [`priorityClassName`](./values.yaml#L1538) | [Priority classs](https://kubernetes.io/docs/concepts/scheduling-eviction/pod-priority-preemption/) | `""` |
| [`progressDeadlineSeconds`](./values.yaml#L1512) | Deployment progress deadline in seconds. Allow 25 minutes without rollout progress to cover model warmup. Does not apply to StatefulSets. | `1500` |
| [`replicaCount`](./values.yaml#L1504) | Number of replicas | `1` |
| [`resources`](./values.yaml#L1501) | [Resources](https://kubernetes.io/docs/concepts/configuration/manage-resources-containers/) | `{}` |
| [`schedulerName`](./values.yaml#L1541) | [Scheduler](https://kubernetes.io/docs/concepts/scheduling-eviction/kube-scheduler/) | `""` |
| [`tolerations`](./values.yaml#L1532) | [Node tolerations](https://kubernetes.io/docs/concepts/scheduling-eviction/taint-and-toleration/) | `[]` |
| [`topologySpreadConstraints`](./values.yaml#L1535) | [Topology spread constraints](https://kubernetes.io/docs/concepts/scheduling-eviction/topology-spread-constraints/) | `[]` |
| [`updateStrategy`](./values.yaml#L1507) | [Update strategy](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/#strategy) | `{"rollingUpdate":{},"type":"RollingUpdate"}` |

### Storage resource definitions

| Key | Description | Default |
|-----|-------------|---------|
| [`cloudNativePG`](./values.yaml#L1546) | [CloudNativePG](https://cloudnative-pg.io/) resources | [...](./values.yaml#L1546) |
| [`cloudNativePG.clusterAnnotations`](./values.yaml#L1581) | Cluster annotations | `{}` |
| [`cloudNativePG.clusterLabels`](./values.yaml#L1578) | Cluster labels | `{}` |
| [`cloudNativePG.clusterName`](./values.yaml#L1558) | CloudNativePG custom Cluster name | `"{{ .Release.Name }}-postgres"` |
| [`cloudNativePG.clusterSpec`](./values.yaml#L1562) | CloudNativePG [cluster spec](https://cloudnative-pg.io/documentation/current/cloudnative-pg.v1/#postgresql-cnpg-io-v1-ClusterSpec) | [...](./values.yaml#L1562) |
| [`cloudNativePG.enabled`](./values.yaml#L1549) | Enable CloudNativePG resources | `false` |
| [`cloudNativePG.networkPolicy`](./values.yaml#L1590) | Network policy to allow access to the cluster | `{"enabled":true}` |
| [`cloudNativePG.operatorNamespace`](./values.yaml#L1552) | CloudNativePG operator namespace | `"cnpg-system"` |
| [`cloudNativePG.operatorReleaseName`](./values.yaml#L1555) | CloudNativePG operator release name | `"cloudnative-pg"` |
| [`cloudNativePG.superuserSecret`](./values.yaml#L1584) | Superuser secret to use with the cluster | `{"create":true,"password":"despair","username":"postgres"}` |

### Other Values

| Key | Description | Default |
|-----|-------------|---------|
| [`config.hoard.binaryCopyEnabled`](./values.yaml#L265) | `HOARD_BINARY_COPY_ENABLED` — internal parameter, do not change unless explicitly recommended by Nutrient support. | `true` |
| [`config.hoard.binaryCopyThreshold`](./values.yaml#L267) | `HOARD_BINARY_COPY_THRESHOLD` — internal parameter, do not change unless explicitly recommended by Nutrient support. | `2` |
| [`config.http2SharedRendering.checkinTimeoutMilliseconds`](./values.yaml#L278) | `HTTP2_SHARED_RENDERING_PROCESS_CHECKIN_TIMEOUT` — document processing daemon checkin timeout. Do not change unless explicitly recommended by Nutrient support. | `0` |
| [`config.http2SharedRendering.checkoutTimeoutMilliseconds`](./values.yaml#L281) | `HTTP2_SHARED_RENDERING_PROCESS_CHECKOUT_TIMEOUT` — document processing daemon checkout timeout. Do not change unless explicitly recommended by Nutrient support. | `5000` |
| [`revisionHistoryLimit`](./values.yaml#L1514) | [Revision history limit](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/#clean-up-policy) | `10` |

## Contribution

The chart is validated using [ct](https://github.com/helm/chart-testing/tree/main) [lint](https://github.com/helm/chart-testing/blob/main/doc/ct_lint.md):

```shell
ct lint --target-branch "$(git rev-parse --abbrev-ref HEAD)"
```

## License

This software is licensed under a [modified BSD license](LICENSE).

## Support, Issues and License Questions

Nutrient offers support via https://support.nutrient.io/hc/en-us/requests/new

Are you [evaluating our SDK](https://www.nutrient.io/sdk/)? That's great, we're happy to help out! To make sure this is fast, please use a work email and have someone from your company fill out our sales form: https://www.nutrient.io/contact-sales/

----------------------------------------------
Autogenerated from chart metadata using [helm-docs v1.14.2](https://github.com/norwoodj/helm-docs/releases/v1.14.2)
