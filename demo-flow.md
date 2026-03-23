# Demo Flow: API Contracts with Crossplane Extra Resources

KubeCon EU 2026 — "Two teams, one contract, zero implicit coupling."

---

## Act 1 — The Problem (2 min)

Show the implicit coupling anti-pattern:
- Team Infra provisions a FlexibleServer and dumps creds into a secret
- Team App hardcodes the secret key names by convention
- Rename one key → silent failure in prod

**Punchline:** "This is how most teams do it today. Let's fix it."

---

## Act 2 — The Contract (3 min)

Show the XRD status fields as a versioned API boundary:

```bash
kubectl get crd sqlinstances.azure.platform.upbound.io -o yaml | grep -A 20 status:
```

Point out `status.endpoint` and `status.port` — that's the contract. Not the secret
name, not the VNet topology, not the FlexibleServer SKU.

---

## Act 3 — Live Demo (8–10 min)

**Step 1:** Team Infra provisions the SQLInstance

```bash
kubectl apply -f examples/sqlinstance-xr.yaml
crossplane beta trace SQLInstance/prod-db-mysql
# Wait for status.endpoint to populate — contract fulfilled
```

**Step 2:** Walk through the 3-phase reconciliation (the "wow" moment)

Open `functions/appdatabase/main.py` and narrate:

| Phase | What happens |
|---|---|
| Phase 1 | Request SQLInstance by name — not found → `READY_FALSE`, return |
| Phase 2 | XR found → request its connection secret — empty → `READY_FALSE`, return |
| Phase 3 | Endpoint available → create Secret, ProviderConfig, Database, User, Grant |

**Key point:** Each phase is a separate reconcile loop — no polling, no retry hacks.
Crossplane's reconciler IS the retry mechanism.

**Step 3:** Team App provisions AppDatabase

```bash
kubectl create secret generic orders-svc-password --from-literal=password=<pw>
kubectl apply -f examples/appdatabase-xr.yaml
crossplane beta trace AppDatabase/orders-db
```

**Step 4:** Verify the connection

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

---

## Act 4 — The Contract Test (3 min)

**"What happens if Team Infra breaks the contract?"**

```bash
up test run tests/test-appdatabase
```

Show the test fixture in `tests/test-appdatabase/` — it injects extra resources as
fixtures, no live cluster needed.

Then simulate a breaking change: remove `status.endpoint` from the XRD → test fails
immediately. This is the CI gate that protects every consumer team.

---

## Act 5 — E2E Validation (optional / pre-recorded)

```bash
up test run tests/e2etest-appdatabase --e2e --local
```

Shows the full cross-team stack — Network, SQLInstance, AppDatabase — spinning up on
a live Upbound control plane.

---

## Key Talking Points

| Topic | Message |
|---|---|
| Extra Resources | "Composition-of-compositions — explicit, observable, testable" |
| XRD as contract | "Breaking `status.endpoint` is a breaking API change, caught in CI" |
| 3-phase pattern | "No polling — Crossplane's reconciler IS the retry mechanism" |
| Offline testing | "CI validates cross-team contracts without a live cluster" |
| Namespaced XRs | "Crossplane v2 scopes — team isolation built in" |
