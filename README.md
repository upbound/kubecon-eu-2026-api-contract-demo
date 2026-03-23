# api-contract-demo

KubeCon EU 2026 demo — XRD-level API contracts between platform teams using
Crossplane v2 namespaced composite resources.

## The Problem: Cross-Provider Integration is Hard

Different teams use different providers. Team Infrastructure owns `provider-azure`
(FlexibleServer, VNet, DNS). Team Application owns `provider-sql` (Database, User,
Grant). These providers have no built-in knowledge of each other — `provider-sql`
compositions have no way to discover endpoints or credentials managed by
`provider-azure`.

Without explicit contracts, teams end up reading provider-specific connection
secrets directly, extracting hostnames and ports by convention. This implicit
coupling breaks silently: Team Infrastructure renames a secret key, 50 consumer
teams fail in production.

### Solution: Extra Resources + XRD API Contracts

Crossplane's **Extra Resources** mechanism lets a composition function declare
dynamic dependencies on any MR or XR at runtime — across providers and teams:

- Import ANY resource from ANY MR or XR
- Makes cross-team dependencies explicit and observable
- Enables composition of compositions — XRs consuming other XRs
- Fully testable offline: inject extra resources as test fixtures

The XRD (`status.endpoint`, `status.port`) is the explicit, versioned contract
boundary. Breaking it is a breaking change — caught in CI before reaching any
consumer team.

## Architecture

Two teams, two XRDs, one explicit contract.

```
Team Infrastructure                        Team Application
────────────────────────────────────────   ─────────────────────────────────────
configuration-azure-database               api-contract-demo (this repo)

  SQLInstance XR                             AppDatabase XR
  ├─ Network (VNet + subnets)                ├─ MySQL Database
  ├─ MySQL FlexibleServer                    ├─ MySQL User  (external-name = userName)
  ├─ PrivateDNSZone (private mode)           ├─ MySQL Grant (privileges)
  ├─ FirewallRule   (public mode)            ├─ ProviderConfig ──► derived Secret
  └─ status:                                 └─ Secret (mysql-creds)
       endpoint: <fqdn>    ◄── contract ──────── reads status.endpoint + status.port
       port: "3306"                              + username/password from infra secret
```

### XRD Contract Fields

`SQLInstance` publishes two typed status fields as its stable API contract:

| Field | Description |
|---|---|
| `status.endpoint` | FQDN of the provisioned MySQL FlexibleServer |
| `status.port` | Port (`3306`) |

`AppDatabase` consumes the SQLInstance by name only. No VNet topology, no
FlexibleServer SKU, no subnet delegation — only the contract fields.

### AppDatabase Composition — 3-Phase Flow

The embedded Python function uses dynamic required-resource requests across
three reconciliation phases. No polling — Crossplane's reconciler loop is the
retry mechanism.

```mermaid
sequenceDiagram
    participant R as Crossplane Reconciler
    participant F as AppDatabase Function
    participant XI as SQLInstance XR<br/>(Team Infra)
    participant IS as Infra Secret<br/>(Team Infra)
    participant MR as MySQL Resources<br/>(provider-sql)

    R->>F: reconcile AppDatabase

    note over F: Phase 1 — required-resource: SQLInstance
    F-->>R: requirements: SQLInstance/prod-db-mysql
    R->>XI: fetch
    XI-->>R: not ready (endpoint empty)
    R->>F: reconcile (no SQLInstance yet)
    F-->>R: READY_FALSE ↩ return

    R->>F: reconcile AppDatabase

    note over F: Phase 1 ✓ — required-resource: infra secret
    F-->>R: requirements: SQLInstance + Secret/prod-db-credentials
    R->>XI: fetch → status.endpoint ✓  status.port ✓
    R->>IS: fetch
    IS-->>R: empty
    R->>F: reconcile (secret empty)
    F-->>R: READY_FALSE ↩ return

    R->>F: reconcile AppDatabase

    note over F: Phase 1 ✓  Phase 2 ✓ — create all resources
    R->>XI: fetch → endpoint ✓
    R->>IS: fetch → username + password ✓
    F->>MR: Secret (mysql-creds)  endpoint+port from XR status<br/>username+password from infra secret
    F->>MR: ProviderConfig → mysql-creds
    F->>MR: Database / User / Grant
    F-->>R: READY_TRUE
```

## Demo Flow

### Prerequisites

- [Upbound CLI](https://docs.upbound.io/cli/) (`up`) — used for building,
  running, and testing compositions locally. The composition testing
  functionality demonstrated here is being proposed for upstream Crossplane CLI:
  [crossplane/crossplane#6840](https://github.com/crossplane/crossplane/issues/6840)
- Azure credentials file

```bash
export UP_CLOUD_CREDENTIALS=$(cat /path/to/azure-credentials.json)
```

### Step 1 — Team Infrastructure provisions SQLInstance

```yaml
# examples/sqlinstance-xr.yaml
apiVersion: azure.platform.upbound.io/v1alpha1
kind: SQLInstance
metadata:
  name: prod-db-mysql
  namespace: default
spec:
  crossplane:
    compositionSelector:
      matchLabels:
        dbengine: mysql
  parameters:
    region: germanywestcentral
    storageGB: 32
    version: "8.0.21"
    networkRef:
      id: prod-net
    passwordSecretRef:
      name: mysql-admin-password
      key: password
    publicNetworkAccess: Enabled        # optional, default: Disabled
    firewallRules:
      - name: allow-all
        startIpAddress: "0.0.0.0"
        endIpAddress: "255.255.255.255"
  writeConnectionSecretToRef:
    name: prod-db-credentials           # ← the only contract boundary
```

```bash
kubectl apply -f examples/sqlinstance-xr.yaml
crossplane beta trace SQLInstance/prod-db-mysql
```

Once `status.endpoint` is populated, Team Infrastructure has fulfilled the
contract.

### Step 2 — Team Application provisions AppDatabase

```yaml
# examples/appdatabase-xr.yaml
apiVersion: azure.platform.upbound.io/v1alpha1
kind: AppDatabase
metadata:
  name: orders-db
  namespace: default
spec:
  parameters:
    sqlInstanceRef:
      name: prod-db-mysql       # only infra coupling: the SQLInstance name
    databaseName: orders
    userName: orders-svc
    userPasswordSecretRef:
      name: orders-svc-password # Team App owns this secret
      namespace: default
      key: password
  writeConnectionSecretToRef:
    name: orders-db-credentials
```

```bash
kubectl create secret generic orders-svc-password \
  --from-literal=password=<your-password>

kubectl apply -f examples/appdatabase-xr.yaml
crossplane beta trace AppDatabase/orders-db
```

### Step 3 — Verify Connection

```bash
HOST=$(kubectl get secret orders-db-mysql-creds -n default \
  -o jsonpath='{.data.endpoint}' | base64 -d)

PASS=$(kubectl get secret orders-svc-password -n default \
  -o jsonpath='{.data.password}' | base64 -d)

mysql -h "$HOST" -u orders-svc -p"$PASS" --ssl orders
```

```sql
SELECT CURRENT_USER();
SHOW GRANTS FOR CURRENT_USER();
```

## Contract Test

The composition test (`tests/test-appdatabase/`) validates the XRD contract in
CI without a live cluster. If Team Infrastructure renames
`spec.writeConnectionSecretToRef.name` or removes `status.endpoint`, this test
fails before the change reaches any consumer.

```bash
up test run tests/test-appdatabase
```

## E2E Test

The e2e test (`tests/e2etest-appdatabase/`) provisions the full cross-team
stack — Network, SQLInstance, AppDatabase — on a live Upbound control plane.

```bash
up test run tests/e2etest-appdatabase --e2e --local
```

## Testing

```bash
# Composition tests (no cluster required)
up test run tests/test-appdatabase

# E2E tests (spins up a local control plane, requires Azure credentials)
export UP_CLOUD_CREDENTIALS=$(cat /path/to/azure-credentials.json)
up test run tests/e2etest-appdatabase --e2e --local
```

## Dependencies

| Dependency | Purpose |
|---|---|
| `upbound/configuration-azure-database` | SQLInstance XRD + MySQL FlexibleServer composition |
| `crossplane-contrib/provider-sql` | MySQL Database, User, Grant managed resources |
| `crossplane-contrib/function-auto-ready` | Marks XR ready when all composed resources are ready |
