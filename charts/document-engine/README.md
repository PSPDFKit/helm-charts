# Document Engine Helm chart

![Version: 8.13.0](https://img.shields.io/badge/Version-8.13.0-informational?style=flat-square) ![Type: application](https://img.shields.io/badge/Type-application-informational?style=flat-square) ![AppVersion: 1.21.0](https://img.shields.io/badge/AppVersion-1.21.0-informational?style=flat-square)

Document Engine is a backend software for processing documents and powering automation workflows.

**Homepage:** <https://www.nutrient.io/sdk/document-engine>

* [Using this chart](#using-this-chart)
* [Database and asset storage](#database-and-asset-storage)
  * [PostgreSQL](#postgresql)
  * [Object storage](#object-storage)
  * [Rendering cache](#rendering-cache)
  * [Persistent local cache](#persistent-local-cache)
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
  * [Dashboard](#dashboard)
  * [Environment](#environment)
  * [Metadata](#metadata)
  * [Networking](#networking)
  * [Observability](#observability)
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

### Token sign-in to PostgreSQL

With `database.postgres.auth` set to `azure` or `aws`, Document Engine 1.22.0 or later signs in to PostgreSQL with a token instead of a password:

* `azure`: a Microsoft Entra access token, for Azure Database for PostgreSQL flexible server.
* `aws`: an IAM authentication token, for Amazon RDS for PostgreSQL and Aurora PostgreSQL.

In these modes the chart:

* sets `PGAUTH`;
* renders neither `PGPASSWORD` nor `PG_ADMIN_PASSWORD`. Document Engine stops at startup when `PG_ADMIN_PASSWORD` is set, so keep both out of `externalSecretName` and `externalAdminSecretName` too;
* fails to render unless `database.postgres.tls.enabled`, `tls.verify` and `tls.hostVerify` are all `true`, because Document Engine sends the token only to a server whose certificate it has checked.

Set `database.postgres.username` (`PGUSER`) to the PostgreSQL role, not a client ID. On Azure this is usually the managed identity's name or the service principal's display name, unless you mapped a different role. On AWS use the database user granted `rds_iam` and authorized by the IAM policy. The chart defaults to `postgres`. Without a username setting, Document Engine itself defaults to `pssync`; it can't infer a role from cloud credentials.

Document Engine defaults `PGSSL` to `true` for both token methods. The chart sets it explicitly, so enable TLS in your values. For inline migrations, set `adminUsername` to the same role as `username`: `PG_ADMIN_USER` overrides the login at runtime too.

* `aws`:
  * EKS IAM roles for service accounts: annotate the service account with the role (`eks.amazonaws.com/role-arn` in `serviceAccount.annotations`).
  * EKS Pod Identity: associate the role with the chart's service account through EKS; no annotation is needed.
  * Document Engine can also use the node's instance role, but not the keys in `assetStorage.s3`.
  * For a separate database identity, set `PG_AWS_ROLE_ARN` in `extraEnvs`, provide `PG_AWS_ACCESS_KEY_ID` and `PG_AWS_SECRET_ACCESS_KEY` from a Secret through `extraEnvFrom`, or both.
  * Set `PG_AWS_REGION` in `extraEnvs` when the pod's `AWS_REGION` is unset or names another region.
  * Set `host` to the endpoint that RDS lists, since the token is signed for that host name.
  * The container doesn't trust the Amazon RDS certificate authorities: put the [bundle for the database's region](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/UsingWithRDS.SSL.html) in `tls.trustBundle`, or mount it with `certificateTrust.customCertificates` and name it in `tls.trustFileName`.
* `azure`:
  * The migration account needs `azure_pg_admin` membership even if the extensions are already installed. A separate runtime account doesn't.
  * AKS workload identity: annotate the service account with the identity's client ID (`azure.workload.identity/client-id` in `serviceAccount.annotations`) and set `azure.workload.identity/use: "true"` in `podLabels`. An inherited job copies this label.
  * Otherwise, a managed identity or a service principal, the same identity as Azure Blob Storage, or an identity of the database's own through `PG_AZURE_CLIENT_ID` and the other `PG_AZURE_*` identity variables, with any client secret from a Secret through `extraEnvFrom`.

For database permissions and upgrades, see [PostgreSQL cloud authentication](https://www.nutrient.io/guides/document-engine/configuration/postgresql-cloud-authentication/). Replace the example database, login, endpoint and identity with yours. When upgrading, check that your values don't pin an image older than 1.22.0.

Amazon RDS with IAM roles for service accounts: create the release namespace first, then create the CA ConfigMap there. This example uses `eu-west-1` and the `document-engine` namespace:

```sh
curl -fsSLo eu-west-1-bundle.pem https://truststore.pki.rds.amazonaws.com/eu-west-1/eu-west-1-bundle.pem &&
  kubectl -n document-engine create configmap rds-ca --from-file=eu-west-1-bundle.pem
```

```yaml
cloudNativePG:
  enabled: false
serviceAccount:
  name: document-engine
  annotations:
    eks.amazonaws.com/role-arn: arn:aws:iam::123456789012:role/document-engine
certificateTrust:
  customCertificates:
    - name: rds
      path: rds-ca.pem
      configMap:
        name: rds-ca
        key: eu-west-1-bundle.pem
extraEnvs:
  - name: PG_AWS_REGION
    value: eu-west-1
database:
  postgres:
    auth: aws
    host: document-engine.abcdefghijkl.eu-west-1.rds.amazonaws.com
    port: 5432
    database: document-engine
    username: document_engine
    adminUsername: document_engine
    tls:
      enabled: true
      verify: true
      hostVerify: true
      trustFileName: rds-ca.pem
```

Azure Database for PostgreSQL with AKS workload identity:

```yaml
cloudNativePG:
  enabled: false
serviceAccount:
  name: document-engine
  annotations:
    azure.workload.identity/client-id: "00000000-0000-0000-0000-000000000000"
podLabels:
  azure.workload.identity/use: "true"
database:
  postgres:
    auth: azure
    host: document-engine.postgres.database.azure.com
    port: 5432
    database: document-engine
    username: document_engine
    tls:
      enabled: true
      verify: true
      hostVerify: true
  migrationJob:
    enabled: true
    credentials: inherit
```

### Migration job credentials

With `database.migrationJob.enabled: true`, choose how the job signs in with `database.migrationJob.credentials` (Document Engine 1.22.0 or later):

* `inherit` (default for AWS and Azure tokens): use the application's login and service account. That login needs migration privileges. Remove `externalAdminSecretName`; the chart ignores `adminUsername` and `adminPassword`.
* `separate`: give only the job the migration login. For tokens, bind a distinct cloud identity to an existing service account in the release namespace. Grant each identity access to its own database role. For passwords, a different service account is optional.
* For password authentication, omitting the setting keeps the previous behavior: admin credentials can reach both workloads. Set `inherit` explicitly to use the runtime login instead.

For example, follow [Use separate migration credentials](https://www.nutrient.io/guides/document-engine/deployment/helm/#use-separate-migration-credentials) to create and federate `document-engine-migrate`. Apply this override after the AKS example above. Only the migration role needs `azure_pg_admin`:

```yaml
database:
  postgres:
    username: document_engine_runtime
    adminUsername: document_engine_migrator
  migrationJob:
    enabled: true
    credentials: separate
    serviceAccountName: document-engine-migrate
    podLabels:
      azure.workload.identity/use: "true"
```

For separate logins, set the host, database and TLS in chart values. Use distinct `externalSecretName` (`PGUSER`) and `externalAdminSecretName` (`PG_ADMIN_USER`) under `database.postgres`, or set `username` and `adminUsername` as above. With password authentication, include `PGPASSWORD` and `PG_ADMIN_PASSWORD` in their respective Secrets or set `password` and `adminPassword`. When switching to `separate`, don’t reuse legacy admin defaults. Supply non-default credentials or a dedicated admin Secret, including on upgrades with `--reuse-values`. Keep credentials out of shared environment sources and volumes. Helm can't inspect external Secret contents or cloud permissions.

The job grants access to the runtime role by default. A separate job reads only `PGUSER` from the runtime Secret as a fallback if the job has no `PGUSER`. To override the recipient, set `PG_OPERATION_USER` in the migration Secret or `extraEnvs`. Preserve explicit access for any rollback login. Allow database and identity endpoint access from both workloads; `networkPolicy.extraEgress` covers only application pods. To retry a failed job, correct the settings and run the Helm upgrade again.

## Object storage

To offload the bulk of binary storage from the database,
Document Engine can [utilise](https://www.nutrient.io/guides/document-engine/configuration/asset-storage/) S3-compatible object storage or Azure Blob Storage.

In addition to the managed services (Amazon S3, Google Cloud Storage, many others), there are also options for self-hosting, including, but not limited to [Ceph](https://ceph.io/en/), [Garage](https://garagehq.deuxfleurs.fr/).

The latter is a lightweight way to implement S3-compatible buckets in a vendor-agnostic way.
However, this chart does not attempt to manage Garage resources directly.

## Rendering cache

Rendering of frequently accessed files can be optimised using [Redis cache](https://www.nutrient.io/guides/document-engine/configuration/cache/).

Public cloud vendors offer managed services (e.g., Amazon ElastiCache),
but there are also well known open source alternatives for Redis clusters operations,
e.g., [Redis operator](https://ot-container-kit.github.io/redis-operator/guide/).

## Persistent local cache

It is possible to improve "warm up" time of restarted and new Document Engine pods by enabling [statefulness](#statefulness).
Note that the size of the volumes (`persistence.size`) must be larger than the local cache size limit (`assetStorage.localCacheSizeMegabytes`).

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
| [`config.requestTimeoutSeconds`](./values.yaml#L88) | Full request timeout in seconds (`SERVER_REQUEST_TIMEOUT`). Should be smaller than `terminationGracePeriodSeconds`, so a request cannot still be running when Kubernetes sends `SIGKILL`. | `60` |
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
| [`database.migrationJob`](./values.yaml#L414) | Database migration jobs. | [...](./values.yaml#L414) |
| [`database.migrationJob.credentials`](./values.yaml#L422) | `inherit` uses the runtime login; `separate` uses dedicated migration credentials. Requires an enabled database and migration job. When null, token authentication uses `inherit`, and password authentication keeps the legacy login and Secret sources. | `nil` |
| [`database.migrationJob.enabled`](./values.yaml#L417) | If `true`, results in `ENABLE_DATABASE_MIGRATIONS=false` in the main Document Engine container | `false` |
| [`database.migrationJob.podLabels`](./values.yaml#L434) | Additional migration job pod labels. For inherited Azure sign-in, the job uses the runtime `azure.workload.identity/use` label; other runtime pod labels are not copied. | `{}` |
| [`database.migrationJob.serviceAccountName`](./values.yaml#L425) | Existing service account for `separate` migrations; it must differ from the runtime account. Required for AWS or Azure sign-in. | `""` |
| [`database.postgres`](./values.yaml#L345) | PostgreSQL database settings | [...](./values.yaml#L345) |
| [`database.postgres.adminPassword`](./values.yaml#L374) | `PG_ADMIN_PASSWORD`, only with `auth: password`. Required for generated separate password credentials and ignored for inherited credentials. Defaults to `despair` for legacy and inline migrations. | `nil` |
| [`database.postgres.adminUsername`](./values.yaml#L371) | `PG_ADMIN_USER`. Required for generated separate credentials and ignored for inherited credentials. Defaults to `postgres` for legacy and inline migrations. | `nil` |
| [`database.postgres.auth`](./values.yaml#L362) | How Document Engine signs in to PostgreSQL (`PGAUTH`): `password`, `azure` (a Microsoft Entra token, for Azure Database for PostgreSQL) or `aws` (an IAM token, for Amazon RDS and Aurora PostgreSQL). `azure` and `aws` render neither `PGPASSWORD` nor `PG_ADMIN_PASSWORD`, and need `tls.enabled`, `tls.verify` and `tls.hostVerify`. See [Token sign-in to PostgreSQL](#token-sign-in-to-postgresql) | `"password"` |
| [`database.postgres.database`](./values.yaml#L354) | `PGDATABASE` | `"document-engine"` |
| [`database.postgres.externalAdminSecretName`](./values.yaml#L385) | External secret for administrative database credentials, used for migrations: `PG_ADMIN_USER` and, with `auth: password`, `PG_ADMIN_PASSWORD`. Not allowed with inherited migration credentials. With `separate`, only the job imports this Secret, and it may also contain `PG_OPERATION_USER`. | `""` |
| [`database.postgres.externalSecretName`](./values.yaml#L380) | Use external secret for database credentials. `PGUSER` and, with `auth: password`, `PGPASSWORD` must be provided and, if not defined: `PGDATABASE`, `PGHOST`, `PGPORT`, `PGSSL`. For `separate` migrations, set database and TLS settings in chart values; the job reads only `PGUSER` from this Secret. | `""` |
| [`database.postgres.host`](./values.yaml#L348) | `PGHOST`, if not set, and `cloudNativePG.enabled`, will rely on the Cluster | `""` |
| [`database.postgres.password`](./values.yaml#L368) | `PGPASSWORD`, only with `auth: password` | `"despair"` |
| [`database.postgres.port`](./values.yaml#L351) | `PGPORT` | `5432` |
| [`database.postgres.tls`](./values.yaml#L390) | TLS settings | [...](./values.yaml#L390) |
| [`database.postgres.tls.commonName`](./values.yaml#L403) | Common name for the certificate (`PGSSL_CERT_COMMON_NAME`), defaults to `PGHOST` value | `""` |
| [`database.postgres.tls.enabled`](./values.yaml#L393) | Enable TLS (`PGSSL`) | `false` |
| [`database.postgres.tls.hostVerify`](./values.yaml#L399) | Negated `PGSSL_DISABLE_HOSTNAME_VERIFY` | `true` |
| [`database.postgres.tls.trustBundle`](./values.yaml#L407) | Trust bundle for PostgreSQL, sets `PGSSL_CA_CERTS`, mutually exclusive with `trustFileName` and takes precedence | `""` |
| [`database.postgres.tls.trustFileName`](./values.yaml#L410) | Path from `certificateTrust.customCertificates`, wraps around `PGSSL_CA_CERT_PATH` | `""` |
| [`database.postgres.tls.verify`](./values.yaml#L396) | Negated `PGSSL_DISABLE_VERIFY` | `true` |
| [`database.postgres.username`](./values.yaml#L365) | `PGUSER` | `"postgres"` |

### Document lifecycle

| Key | Description | Default |
|-----|-------------|---------|
| [`documentLifecycle`](./values.yaml#L439) | Document lifecycle management |  |
| [`documentLifecycle.bulkDocumentDeletionEnabled`](./values.yaml#L442) | `ENABLE_BULK_DOCUMENT_DELETION`: enable `/api/async/delete_documents` API endpoint | `false` |
| [`documentLifecycle.expirationJob`](./values.yaml#L446) | Regular job to remove documents from the database, requires `documentLifecycle.bulkDocumentDeletionEnabled` to be `true` | [...](./values.yaml#L446) |
| [`documentLifecycle.expirationJob.deletionPrefix`](./values.yaml#L459) | Only delete documents with IDs beginning with this prefix. Leave empty to delete all documents matching the time filter. | `"ephemeral"` |
| [`documentLifecycle.expirationJob.enabled`](./values.yaml#L449) | Enable the document expiration job | `false` |
| [`documentLifecycle.expirationJob.keepHours`](./values.yaml#L455) | Documents TTL in hours | `24` |
| [`documentLifecycle.expirationJob.schedule`](./values.yaml#L452) | Expiration job schedule in cron format | `"13 * * * *"` |
| [`documentLifecycle.expirationJob.serviceAccountName`](./values.yaml#L470) | Service account name to specify for the expiration jobs | `""` |

### Asset storage

| Key | Description | Default |
|-----|-------------|---------|
| [`assetStorage`](./values.yaml#L481) | Everything about storing and caching assets |  |
| [`assetStorage.azure`](./values.yaml#L553) | Azure blob storage settings, in case `assetStorage.backendType` is set to `azure` | [...](./values.yaml#L553) |
| [`assetStorage.azure.container`](./values.yaml#L564) | `AZURE_STORAGE_DEFAULT_CONTAINER` | `""` |
| [`assetStorage.backendFallback`](./values.yaml#L500) | Asset storage fallback settings | [...](./values.yaml#L500) |
| [`assetStorage.backendFallback.enabled`](./values.yaml#L503) | `ENABLE_ASSET_STORAGE_FALLBACK` | `false` |
| [`assetStorage.backendFallback.enabledAzure`](./values.yaml#L512) | `ENABLE_ASSET_STORAGE_FALLBACK_AZURE` | `false` |
| [`assetStorage.backendFallback.enabledPostgres`](./values.yaml#L506) | `ENABLE_ASSET_STORAGE_FALLBACK_POSTGRES` | `false` |
| [`assetStorage.backendFallback.enabledS3`](./values.yaml#L509) | `ENABLE_ASSET_STORAGE_FALLBACK_S3` | `false` |
| [`assetStorage.backendType`](./values.yaml#L493) | Asset storage backend is only available if `database.enabled` is `true` Sets `ASSET_STORAGE_BACKEND`: `built-in`, `s3` or `azure` | `"built-in"` |
| [`assetStorage.fileUploadTimeoutSeconds`](./values.yaml#L496) | `FILE_UPLOAD_TIMEOUT_MS` in seconds | `30` |
| [`assetStorage.localCacheSizeMegabytes`](./values.yaml#L485) | Sets local asset storage value in megabytes Results in `ASSET_STORAGE_CACHE_SIZE` (in bytes) | `2000` |
| [`assetStorage.localCacheTimeoutSeconds`](./values.yaml#L489) | Sets local asset storage cache timeout in seconds Results in `ASSET_STORAGE_CACHE_TIMEOUT` (in milliseconds) | `5` |
| [`assetStorage.redis`](./values.yaml#L582) | Redis settings for caching and prerendering | [...](./values.yaml#L582) |
| [`assetStorage.redis.database`](./values.yaml#L600) | `REDIS_DATABASE` | `""` |
| [`assetStorage.redis.enabled`](./values.yaml#L585) | `USE_REDIS_CACHE` | `false` |
| [`assetStorage.redis.externalSecretName`](./values.yaml#L637) | External secret name. Must contain `REDIS_USERNAME` and `REDIS_PASSWORD` if they are needed, and _may_ set other values | `""` |
| [`assetStorage.redis.host`](./values.yaml#L594) | `REDIS_HOST` | `"{{ .Release.Name }}-redis-master"` |
| [`assetStorage.redis.password`](./values.yaml#L626) | `REDIS_PASSWORD` | `""` |
| [`assetStorage.redis.port`](./values.yaml#L597) | `REDIS_PORT` | `6379` |
| [`assetStorage.redis.sentinel`](./values.yaml#L605) | Redis Sentinel | [...](./values.yaml#L605) |
| [`assetStorage.redis.tls`](./values.yaml#L630) | TLS settings |  |
| [`assetStorage.redis.tls.enabled`](./values.yaml#L633) | Enable TLS (`REDIS_SSL`) | `false` |
| [`assetStorage.redis.ttlSeconds`](./values.yaml#L591) | `REDIS_TTL` Time to live in seconds | `86400` |
| [`assetStorage.redis.useTtl`](./values.yaml#L588) | `USE_REDIS_TTL_FOR_PRERENDERING` | `true` |
| [`assetStorage.redis.username`](./values.yaml#L623) | `REDIS_USERNAME` | `""` |
| [`assetStorage.s3`](./values.yaml#L516) | S3 backend storage settings, in case `assetStorage.backendType` is set to `s3 | [...](./values.yaml#L516) |
| [`assetStorage.s3.bucket`](./values.yaml#L527) | `ASSET_STORAGE_S3_BUCKET` | `"document-engine-assets"` |
| [`assetStorage.s3.region`](./values.yaml#L530) | `ASSET_STORAGE_S3_REGION` | `"us-east-1"` |

### Statefulness

| Key | Description | Default |
|-----|-------------|---------|
| [`persistence`](./values.yaml#L655) | Persistent storage settings for StatefulSet pods. Only used when `workloadType` is `StatefulSet`. | [...](./values.yaml#L655) |
| [`persistence.accessModes`](./values.yaml#L661) | PVC access modes | `["ReadWriteOnce"]` |
| [`persistence.annotations`](./values.yaml#L671) | Annotations for each PVC | `{}` |
| [`persistence.mountPath`](./values.yaml#L668) | Mount path inside the container | `"/srv/pspdfkit/assets"` |
| [`persistence.selectorLabels`](./values.yaml#L674) | Selector labels for PVCs | `{}` |
| [`persistence.size`](./values.yaml#L665) | PVC storage size | `"10Gi"` |
| [`persistence.storageClassName`](./values.yaml#L658) | Storage class for PVCs. Empty string uses cluster default. | `"standard"` |
| [`podManagementPolicy`](./values.yaml#L649) | Pod management policy for StatefulSet: `OrderedReady` or `Parallel`. Only used when `workloadType` is `StatefulSet`. | `"OrderedReady"` |
| [`workloadType`](./values.yaml#L644) | Workload type: `Deployment` or `StatefulSet`. When `StatefulSet`, persistent storage is provisioned per pod via volumeClaimTemplates. **Note:** Switching an existing release from Deployment to StatefulSet requires deleting the existing Deployment first, as Kubernetes cannot change a resource kind in-place. | `"Deployment"` |

### Digital signatures

| Key | Description | Default |
|-----|-------------|---------|
| [`documentSigningService`](./values.yaml#L679) | Signing service parameters |  |
| [`documentSigningService.cadesLevel`](./values.yaml#L705) | `DIGITAL_SIGNATURE_CADES_LEVEL` | `"b-lt"` |
| [`documentSigningService.certificateCheckTime`](./values.yaml#L708) | `DIGITAL_SIGNATURE_CERTIFICATE_CHECK_TIME` | `"current_time"` |
| [`documentSigningService.defaultSignatureLocation`](./values.yaml#L699) | `DEFAULT_SIGNATURE_LOCATION` | `"Head Quarters"` |
| [`documentSigningService.defaultSignatureReason`](./values.yaml#L695) | `DEFAULT_SIGNATURE_REASON` | `"approved"` |
| [`documentSigningService.defaultSignerName`](./values.yaml#L691) | `DEFAULT_SIGNER_NAME` | `"John Doe"` |
| [`documentSigningService.enabled`](./values.yaml#L682) | Enable signing service integration | `false` |
| [`documentSigningService.hashAlgorithm`](./values.yaml#L702) | `DIGITAL_SIGNATURE_HASH_ALGORITHM` | `"sha512"` |
| [`documentSigningService.timeoutSeconds`](./values.yaml#L688) | `SIGNING_SERVICE_TIMEOUT` in seconds | `10` |
| [`documentSigningService.timestampAuthority`](./values.yaml#L712) | Timestamp Authority (TSA) settings | [...](./values.yaml#L712) |
| [`documentSigningService.timestampAuthority.url`](./values.yaml#L715) | `TIMESTAMP_AUTHORITY_URL` | `"https://freetsa.org/"` |
| [`documentSigningService.url`](./values.yaml#L685) | `SIGNING_SERVICE_URL` | `"https://signing-thing.local/sign"` |

### Document conversion

| Key | Description | Default |
|-----|-------------|---------|
| [`documentConversion`](./values.yaml#L728) | Document conversion parameters |  |
| [`documentConversion.spreadsheetMaxContentHeightMm`](./values.yaml#L732) | Maximal spreadsheet content height in millimetres (`SPREADSHEET_MAX_CONTENT_HEIGHT_MM`). Defaults to `0` for unlimited height. | `0` |
| [`documentConversion.spreadsheetMaxContentWidthMm`](./values.yaml#L736) | Maximal spreadsheet content width in millimetres (`SPREADSHEET_MAX_CONTENT_WIDTH_MM`). Defaults to `0` for unlimited width. | `0` |

### Clustering

| Key | Description | Default |
|-----|-------------|---------|
| [`clustering`](./values.yaml#L741) | Clustering settings |  |
| [`clustering.enabled`](./values.yaml#L744) | `CLUSTERING_ENABLED`, enable clustering, only works when `replicaCount` is greater than 1 | `false` |
| [`clustering.method`](./values.yaml#L747) | `CLUSTERING_METHOD`, only `kubernetes_dns` is currently supported | `"kubernetes_dns"` |

### Dashboard

| Key | Description | Default |
|-----|-------------|---------|
| [`dashboard`](./values.yaml#L758) | Document Engine Dashboard settings |  |
| [`dashboard.auth`](./values.yaml#L778) | Dashboard authentication | [...](./values.yaml#L778) |
| [`dashboard.auth.externalSecret`](./values.yaml#L788) | Use an external secret for dashboard credentials | [...](./values.yaml#L788) |
| [`dashboard.auth.externalSecret.name`](./values.yaml#L791) | External secret name | `""` |
| [`dashboard.auth.externalSecret.passwordKey`](./values.yaml#L797) | Secret key name for the password | `"DASHBOARD_PASSWORD"` |
| [`dashboard.auth.externalSecret.usernameKey`](./values.yaml#L794) | Secret key name for the username | `"DASHBOARD_USERNAME"` |
| [`dashboard.auth.password`](./values.yaml#L784) | `DASHBOARD_PASSWORD` — will generate a random password if not set | `""` |
| [`dashboard.auth.username`](./values.yaml#L781) | `DASHBOARD_USERNAME` | `"admin"` |
| [`dashboard.enabled`](./values.yaml#L761) | Enable dashboard | `true` |
| [`dashboard.rateLimitingEnabled`](./values.yaml#L766) | `DASHBOARD_RATE_LIMITING_ENABLED` — enables rate limiting for dashboard authentication to prevent brute force attacks. When enabled, failed authentication attempts are tracked per IP address. | `true` |
| [`dashboard.rateLimitingMaxRequests`](./values.yaml#L770) | `DASHBOARD_RATE_LIMITING_MAX_REQUESTS` — maximum number of failed authentication attempts allowed per IP address within the time window before blocking. | `5` |
| [`dashboard.rateLimitingWindowMs`](./values.yaml#L774) | `DASHBOARD_RATE_LIMITING_WINDOW_MS` — time window in milliseconds for tracking failed authentication attempts. After this period, the counter resets. | `60000` |

### Environment

| Key | Description | Default |
|-----|-------------|---------|
| [`extraEnvFrom`](./values.yaml#L993) | Extra environment variables from resources | `[]` |
| [`extraEnvs`](./values.yaml#L990) | Extra environment variables | `[]` |
| [`extraVolumeMounts`](./values.yaml#L999) | Additional volume mounts for Document Engine container | `[]` |
| [`extraVolumes`](./values.yaml#L996) | Additional volumes | `[]` |
| [`image`](./values.yaml#L949) | Image settings. If `image.tag` is empty, the chart uses the `nutrient.io/image-tag` annotation in `Chart.yaml`, else the chart `appVersion`. `helm show chart` shows both. | [...](./values.yaml#L949) |
| [`imagePullSecrets`](./values.yaml#L957) | Pull secrets | `[]` |
| [`initContainers`](./values.yaml#L1005) | Init containers | `[]` |
| [`podSecurityContext`](./values.yaml#L976) | Pod security context | `{"fsGroup":999}` |
| [`securityContext`](./values.yaml#L980) | Security context | `{}` |
| [`serviceAccount`](./values.yaml#L969) | ServiceAccount | [...](./values.yaml#L969) |
| [`sidecars`](./values.yaml#L1002) | Additional containers | `[]` |

### Metadata

| Key | Description | Default |
|-----|-------------|---------|
| [`deploymentAnnotations`](./values.yaml#L1015) | Workload annotations (`Deployment`/`StatefulSet`) | `{}` |
| [`deploymentExtraSelectorLabels`](./values.yaml#L1020) | Additional selector labels for the workload (`Deployment`/`StatefulSet`) **Note:** Kubernetes selectors are immutable. Changing this value after first install may require recreating the workload. | `{}` |
| [`fullnameOverride`](./values.yaml#L964) | Release full name override | `""` |
| [`nameOverride`](./values.yaml#L961) | Release name override | `""` |
| [`podAnnotations`](./values.yaml#L1012) | Pod annotations | `{}` |
| [`podLabels`](./values.yaml#L1009) | Pod labels | `{}` |

### Networking

| Key | Description | Default |
|-----|-------------|---------|
| [`envoySidecar`](./values.yaml#L1189) | Envoy sidecar for consistent hashing by document ID | [...](./values.yaml#L1189) |
| [`envoySidecar.adminPort`](./values.yaml#L1205) | Admin port for Envoy | `9901` |
| [`envoySidecar.enabled`](./values.yaml#L1192) | Enable Envoy sidecar for consistent hashing | `false` |
| [`envoySidecar.healthCheck`](./values.yaml#L1209) | Health check configuration for upstream cluster | [...](./values.yaml#L1209) |
| [`envoySidecar.healthCheck.healthyThreshold`](./values.yaml#L1221) | Healthy threshold | `2` |
| [`envoySidecar.healthCheck.interval`](./values.yaml#L1215) | Health check interval | `"10s"` |
| [`envoySidecar.healthCheck.timeout`](./values.yaml#L1212) | Health check timeout | `"5s"` |
| [`envoySidecar.healthCheck.unhealthyThreshold`](./values.yaml#L1218) | Unhealthy threshold | `2` |
| [`envoySidecar.image`](./values.yaml#L1196) | Envoy sidecar image configuration | [...](./values.yaml#L1196) |
| [`envoySidecar.port`](./values.yaml#L1202) | Port where Envoy sidecar listens | `8080` |
| [`envoySidecar.resources`](./values.yaml#L1225) | Resource limits for Envoy sidecar | [...](./values.yaml#L1225) |
| [`extraIngresses`](./values.yaml#L1080) | Additional ingresses, e.g. for the dashboard | [...](./values.yaml#L1080) |
| [`gateway`](./values.yaml#L1096) | Kubernetes [Gateway API](https://gateway-api.sigs.k8s.io/) | [...](./values.yaml#L1096) |
| [`gateway.annotations`](./values.yaml#L1102) | Annotations for the HTTPRoute resource | `{}` |
| [`gateway.enabled`](./values.yaml#L1099) | Enable Gateway API HTTPRoute | `false` |
| [`gateway.extraHTTPRoutes`](./values.yaml#L1170) | Additional HTTPRoutes, e.g. for the dashboard | [...](./values.yaml#L1170) |
| [`gateway.gateway`](./values.yaml#L1132) | Optional [Gateway](https://gateway-api.sigs.k8s.io/api-types/gateway/) resource. Most clusters have Gateways managed by platform teams; enable this only if you want the chart to create one. | [...](./values.yaml#L1132) |
| [`gateway.gateway.addresses`](./values.yaml#L1165) | Gateway [addresses](https://gateway-api.sigs.k8s.io/reference/spec/#gateway.networking.k8s.io/v1.GatewayAddress) | `[]` |
| [`gateway.gateway.annotations`](./values.yaml#L1141) | Annotations for the Gateway resource | `{}` |
| [`gateway.gateway.enabled`](./values.yaml#L1135) | Create a Gateway resource | `false` |
| [`gateway.gateway.gatewayClassName`](./values.yaml#L1138) | GatewayClass name (e.g. `amazon-vpc-lattice`, or a custom ALB class) | `""` |
| [`gateway.gateway.infrastructure`](./values.yaml#L1158) | [Infrastructure](https://gateway-api.sigs.k8s.io/reference/spec/#gateway.networking.k8s.io/v1.GatewayInfrastructure) parameters, e.g. `parametersRef` for AWS Load Balancer Controller | `{}` |
| [`gateway.gateway.labels`](./values.yaml#L1144) | Labels for the Gateway resource | `{}` |
| [`gateway.gateway.listeners`](./values.yaml#L1147) | Gateway [listeners](https://gateway-api.sigs.k8s.io/reference/spec/#gateway.networking.k8s.io/v1.Listener) | `[]` |
| [`gateway.hostnames`](./values.yaml#L1116) | Hostnames for the HTTPRoute | `[]` |
| [`gateway.labels`](./values.yaml#L1105) | Labels for the HTTPRoute resource | `{}` |
| [`gateway.parentRefs`](./values.yaml#L1110) | References to Gateway resources this route attaches to. When `gateway.gateway.enabled` is true and this is empty, the chart-created Gateway is used automatically. See [ParentRef](https://gateway-api.sigs.k8s.io/reference/spec/#gateway.networking.k8s.io/v1.ParentReference) | `[]` |
| [`gateway.rules`](./values.yaml#L1122) | HTTP routing rules. When empty, a default catch-all rule routing to the chart service is created. When rules are provided without `backendRefs`, the chart service is used as the default backend. | `[]` |
| [`ingress`](./values.yaml#L1045) | Ingress | [...](./values.yaml#L1045) |
| [`ingress.annotations`](./values.yaml#L1054) | Ingress annotations | `{}` |
| [`ingress.className`](./values.yaml#L1051) | Ingress class name | `""` |
| [`ingress.enabled`](./values.yaml#L1048) | Enable ingress | `false` |
| [`ingress.hosts`](./values.yaml#L1057) | Hosts | `[]` |
| [`ingress.tls`](./values.yaml#L1071) | Ingress TLS section | `[]` |
| [`networkPolicy`](./values.yaml#L1237) | [Network policy](https://kubernetes.io/docs/concepts/services-networking/network-policies/) | [...](./values.yaml#L1237) |
| [`networkPolicy.allowExternal`](./values.yaml#L1245) | Allow access from anywhere | `true` |
| [`networkPolicy.allowExternalEgress`](./values.yaml#L1269) | Allow the pod to access any range of port and all destinations. | `true` |
| [`networkPolicy.enabled`](./values.yaml#L1240) | Enable network policy | `true` |
| [`networkPolicy.extraEgress`](./values.yaml#L1272) | Extra egress rules | `[]` |
| [`networkPolicy.extraIngress`](./values.yaml#L1248) | Additional ingress rules | `[]` |
| [`networkPolicy.ingressMatchSelectorLabels`](./values.yaml#L1263) | Allow traffic from other namespaces | `[]` |
| [`service`](./values.yaml#L1025) | Service | [...](./values.yaml#L1025) |
| [`service.annotations`](./values.yaml#L1034) | Service annotations | `{}` |
| [`service.internalTrafficPolicy`](./values.yaml#L1037) | Service internal traffic policy | `"Cluster"` |
| [`service.port`](./values.yaml#L1031) | Service port — see also `config.port` | `5000` |
| [`service.trafficDistribution`](./values.yaml#L1040) | Service [traffic distribution policy](https://kubernetes.io/docs/concepts/services-networking/service/#traffic-distribution) | `nil` |
| [`service.type`](./values.yaml#L1028) | Service type | `"ClusterIP"` |

### Observability

| Key | Description | Default |
|-----|-------------|---------|
| [`observability`](./values.yaml#L802) | Observability settings |  |
| [`observability.log`](./values.yaml#L806) | Logs | [...](./values.yaml#L806) |
| [`observability.log.healthcheckLevel`](./values.yaml#L821) | `HEALTHCHECK_LOGLEVEL` — log level for health checks | `"debug"` |
| [`observability.log.level`](./values.yaml#L809) | `LOG_LEVEL` | `"info"` |
| [`observability.log.structured`](./values.yaml#L812) | `LOG_STRUCTURED` — enable structured logging in JSON format | `false` |
| [`observability.log.structuredFlatten`](./values.yaml#L818) | `LOG_STRUCTURED_FLATTEN` — when structured logging is enabled, emit `meta`, `location`, `exception`, and `extra` fields as top-level dotted fields (e.g. `meta.event`, `location.file`) instead of nested JSON. Useful for OpenTelemetry collector pipelines and log backends that index top-level attributes. Only applies when `observability.log.structured` is `true`. | `true` |
| [`observability.metrics`](./values.yaml#L856) | Metrics configuration | [...](./values.yaml#L856) |
| [`observability.metrics.customTags`](./values.yaml#L862) | Global metrics tags for all exporters: `METRICS_CUSTOM_TAGS` | *generated* |
| [`observability.metrics.grafanaDashboard`](./values.yaml#L904) | Grafana dashboard | [...](./values.yaml#L904) |
| [`observability.metrics.grafanaDashboard.configMap`](./values.yaml#L912) | ConfigMap parameters | [...](./values.yaml#L912) |
| [`observability.metrics.grafanaDashboard.configMap.labels`](./values.yaml#L915) | ConfigMap labels | `{"grafana_dashboard":"1"}` |
| [`observability.metrics.grafanaDashboard.enabled`](./values.yaml#L908) | Enable Grafana dashboard. To work, requires Prometheus metrics enabled in `observability.metrics.prometheusEndpoint.enabled` | `false` |
| [`observability.metrics.grafanaDashboard.tags`](./values.yaml#L925) | Dashboard tags | `["Nutrient","document-engine"]` |
| [`observability.metrics.grafanaDashboard.title`](./values.yaml#L922) | Dashboard title | *generated* |
| [`observability.metrics.prometheusEndpoint`](./values.yaml#L866) | Prometheus metrics endpoint settings | [...](./values.yaml#L866) |
| [`observability.metrics.prometheusEndpoint.enabled`](./values.yaml#L869) | Enable Prometheus metrics endpoint, `ENABLE_PROMETHEUS` | `false` |
| [`observability.metrics.prometheusEndpoint.port`](./values.yaml#L872) | Port for the Prometheus metrics endpoint, `PROMETHEUS_PORT` | `10254` |
| [`observability.metrics.prometheusRule`](./values.yaml#L896) | Prometheus [PrometheusRule](https://github.com/prometheus-operator/prometheus-operator/blob/main/Documentation/api.md#monitoring.coreos.com/v1.PrometheusRule) Requires `observability.metrics.prometheusEndpoint.enabled` to be `true` | [...](./values.yaml#L896) |
| [`observability.metrics.serviceMonitor`](./values.yaml#L881) | Prometheus [ServiceMonitor](https://github.com/prometheus-operator/prometheus-operator/blob/main/Documentation/api.md#monitoring.coreos.com/v1.ServiceMonitor) Requires `observability.metrics.prometheusEndpoint.enabled` to be `true` | [...](./values.yaml#L881) |
| [`observability.metrics.statsd`](./values.yaml#L931) | StatsD parameters | [...](./values.yaml#L931) |
| [`observability.metrics.statsd.customTags`](./values.yaml#L944) | StatsD custom tags, `STATSD_CUSTOM_TAGS` | `` |
| [`observability.metrics.statsd.port`](./values.yaml#L940) | StatsD port, `STATSD_PORT` | `9125` |
| [`observability.opentelemetry`](./values.yaml#L825) | OpenTelemetry settings | [...](./values.yaml#L825) |
| [`observability.opentelemetry.enabled`](./values.yaml#L828) | Enable OpenTelemetry (`ENABLE_OPENTELEMETRY`), only tracing is currently supported | `false` |
| [`observability.opentelemetry.otelPropagators`](./values.yaml#L844) | `OTEL_PROPAGATORS`, propagators | `""` |
| [`observability.opentelemetry.otelResourceAttributes`](./values.yaml#L841) | `OTEL_RESOURCE_ATTRIBUTES`, resource attributes | `""` |
| [`observability.opentelemetry.otelServiceName`](./values.yaml#L838) | `OTEL_SERVICE_NAME`, service name | `""` |
| [`observability.opentelemetry.otelTracesSampler`](./values.yaml#L849) | `OTEL_TRACES_SAMPLER`, should normally not be touched to allow custom `parent_based` work, but something like `parentbased_traceidratio` may be considered | `""` |
| [`observability.opentelemetry.otelTracesSamplerArg`](./values.yaml#L852) | `OTEL_TRACES_SAMPLER_ARG`, argument for the sampler | `""` |
| [`observability.opentelemetry.otlpExporterEndpoint`](./values.yaml#L832) | https://opentelemetry.io/docs/specs/otel/configuration/sdk-environment-variables/ `OTEL_EXPORTER_OTLP_ENDPOINT`, if not set, defaults to `http://localhost:4317` | `""` |
| [`observability.opentelemetry.otlpExporterProtocol`](./values.yaml#L835) | `OTEL_EXPORTER_OTLP_PROTOCOL`, if not set, defaults to `grpc` | `""` |

### Pod lifecycle

| Key | Description | Default |
|-----|-------------|---------|
| [`lifecycle`](./values.yaml#L1332) | [Lifecycle](https://kubernetes.io/docs/tasks/configure-pod-container/attach-handler-lifecycle-event/) | `map[]` |
| [`livenessProbe`](./values.yaml#L1302) | [Liveness probe](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/) | [...](./values.yaml#L1302) |
| [`readinessProbe`](./values.yaml#L1315) | [Readiness probe](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/) | [...](./values.yaml#L1315) |
| [`startupProbe`](./values.yaml#L1289) | [Startup probe](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/) | [...](./values.yaml#L1289) |
| [`terminationGracePeriodSeconds`](./values.yaml#L1328) | [Termination grace period](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/). How long Kubernetes waits after `SIGTERM` before `SIGKILL`. To let a long request finish, keep the pod out of rotation before `SIGTERM` using `lifecycle`, and size this above that delay. | `65` |

### Scheduling

| Key | Description | Default |
|-----|-------------|---------|
| [`affinity`](./values.yaml#L1387) | Node affinity | `{}` |
| [`autoscaling`](./values.yaml#L1340) | [Autoscaling](https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/) | [...](./values.yaml#L1340) |
| [`nodeSelector`](./values.yaml#L1384) | [Node selector](https://kubernetes.io/docs/concepts/scheduling-eviction/assign-pod-node/) | `{}` |
| [`podDisruptionBudget`](./values.yaml#L1377) | [Pod disruption budget](https://kubernetes.io/docs/tasks/run-application/configure-pdb/) | [...](./values.yaml#L1377) |
| [`priorityClassName`](./values.yaml#L1396) | [Priority classs](https://kubernetes.io/docs/concepts/scheduling-eviction/pod-priority-preemption/) | `""` |
| [`replicaCount`](./values.yaml#L1365) | Number of replicas | `1` |
| [`resources`](./values.yaml#L1362) | [Resources](https://kubernetes.io/docs/concepts/configuration/manage-resources-containers/) | `{}` |
| [`schedulerName`](./values.yaml#L1399) | [Scheduler](https://kubernetes.io/docs/concepts/scheduling-eviction/kube-scheduler/) | `""` |
| [`tolerations`](./values.yaml#L1390) | [Node tolerations](https://kubernetes.io/docs/concepts/scheduling-eviction/taint-and-toleration/) | `[]` |
| [`topologySpreadConstraints`](./values.yaml#L1393) | [Topology spread constraints](https://kubernetes.io/docs/concepts/scheduling-eviction/topology-spread-constraints/) | `[]` |
| [`updateStrategy`](./values.yaml#L1368) | [Update strategy](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/#strategy) | `{"rollingUpdate":{},"type":"RollingUpdate"}` |

### Storage resource definitions

| Key | Description | Default |
|-----|-------------|---------|
| [`cloudNativePG`](./values.yaml#L1404) | [CloudNativePG](https://cloudnative-pg.io/) resources | [...](./values.yaml#L1404) |
| [`cloudNativePG.clusterAnnotations`](./values.yaml#L1439) | Cluster annotations | `{}` |
| [`cloudNativePG.clusterLabels`](./values.yaml#L1436) | Cluster labels | `{}` |
| [`cloudNativePG.clusterName`](./values.yaml#L1416) | CloudNativePG custom Cluster name | `"{{ .Release.Name }}-postgres"` |
| [`cloudNativePG.clusterSpec`](./values.yaml#L1420) | CloudNativePG [cluster spec](https://cloudnative-pg.io/documentation/current/cloudnative-pg.v1/#postgresql-cnpg-io-v1-ClusterSpec) | [...](./values.yaml#L1420) |
| [`cloudNativePG.enabled`](./values.yaml#L1407) | Enable CloudNativePG resources | `false` |
| [`cloudNativePG.networkPolicy`](./values.yaml#L1448) | Network policy to allow access to the cluster | `{"enabled":true}` |
| [`cloudNativePG.operatorNamespace`](./values.yaml#L1410) | CloudNativePG operator namespace | `"cnpg-system"` |
| [`cloudNativePG.operatorReleaseName`](./values.yaml#L1413) | CloudNativePG operator release name | `"cloudnative-pg"` |
| [`cloudNativePG.superuserSecret`](./values.yaml#L1442) | Superuser secret to use with the cluster | `{"create":true,"password":"despair","username":"postgres"}` |

### Other Values

| Key | Description | Default |
|-----|-------------|---------|
| [`config.hoard.binaryCopyEnabled`](./values.yaml#L265) | `HOARD_BINARY_COPY_ENABLED` — internal parameter, do not change unless explicitly recommended by Nutrient support. | `true` |
| [`config.hoard.binaryCopyThreshold`](./values.yaml#L267) | `HOARD_BINARY_COPY_THRESHOLD` — internal parameter, do not change unless explicitly recommended by Nutrient support. | `2` |
| [`config.http2SharedRendering.checkinTimeoutMilliseconds`](./values.yaml#L278) | `HTTP2_SHARED_RENDERING_PROCESS_CHECKIN_TIMEOUT` — document processing daemon checkin timeout. Do not change unless explicitly recommended by Nutrient support. | `0` |
| [`config.http2SharedRendering.checkoutTimeoutMilliseconds`](./values.yaml#L281) | `HTTP2_SHARED_RENDERING_PROCESS_CHECKOUT_TIMEOUT` — document processing daemon checkout timeout. Do not change unless explicitly recommended by Nutrient support. | `5000` |
| [`revisionHistoryLimit`](./values.yaml#L1372) | [Revision history limit](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/#clean-up-policy) | `10` |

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
