#!/usr/bin/env bash
# demo.sh — KubeCon EU 2026: API Contracts with Crossplane Extra Resources
#
# Uses pre-deployed e2e resources — no infrastructure is created or destroyed.
#
# Usage:
#   ./demo.sh [phase]
#
#   Phases:
#     0   Act 0  — The problem: cross-provider integration
#     1   Act 1  — Show the XRD contract fields
#     2   Act 2  — Team Infra: observe Network + SQLInstance (e2e resources)
#     3   Act 3  — Team App: observe AppDatabase (e2e resources)
#     4   Act 4  — Verify the MySQL connection
#     5   Act 5  — Run composition contract test (no cluster required)
#     6   Act 6  — Break the contract → red test → restore → green
#     all         Run all phases in sequence (default)
#
# Prerequisites:
#   - kubectl context pointing at the demo control plane
#   - crossplane CLI in PATH (for `crossplane beta trace`)
#   - mysql client in PATH (for Act 4)
#   - up CLI in PATH (for Act 5)

# E2E resource names (pre-deployed by the e2e test suite — read-only during demo)
readonly E2E_NETWORK="e2e-net-api-contract"
readonly E2E_SQLINSTANCE="e2e-mysql-api-contract"
readonly E2E_APPDATABASE="e2e-orders-db-api-contract"
readonly E2E_MYSQL_CREDS="e2e-orders-db-api-contract-mysql-creds"
readonly E2E_APP_USER_PW_SECRET="e2e-orders-svc-password"
readonly E2E_NS="default"

set -euo pipefail

# ── Colours ──────────────────────────────────────────────────────────────────
BOLD="\033[1m"
CYAN="\033[1;36m"
GREEN="\033[1;32m"
YELLOW="\033[1;33m"
RESET="\033[0m"

# ── Helpers ───────────────────────────────────────────────────────────────────
header()  { echo -e "\n${CYAN}${BOLD}═══ $* ═══${RESET}\n"; }
step()    { echo -e "${YELLOW}▶ $*${RESET}"; }
ok()      { echo -e "${GREEN}✓ $*${RESET}"; }

# Print command in bold, then execute it
run() {
  echo -e "${BOLD}\$ $*${RESET}"
  eval "$@"
}

pause() {
  echo -e "\n${BOLD}[Press ENTER to continue…]${RESET}"
  read -r
}

# ── Phase 0: The problem ──────────────────────────────────────────────────────
phase0() {
  header "The Hard Part: Cross-Provider Integration"

  echo -e "  ${BOLD}Two teams. Two providers. No shared language.${RESET}"
  echo
  echo -e "  Team Infrastructure   owns  ${CYAN}provider-azure${RESET}  →  FlexibleServer, VNet, DNS"
  echo -e "  Team Application      owns  ${CYAN}provider-sql${RESET}    →  Database, User, Grant"
  echo
  echo -e "  These providers have ${BOLD}no built-in knowledge of each other.${RESET}"
  echo -e "  provider-sql has no way to discover the endpoint managed by provider-azure."
  echo
  echo -e "  ${YELLOW}Without an explicit contract, teams share secrets by convention:${RESET}"
  echo -e "    Team Infra writes  secret/prod-db-credentials  key: endpoint"
  echo -e "    Team App reads     secret/prod-db-credentials  key: endpoint  ← hardcoded"
  echo
  echo -e "  ${YELLOW}Team Infra renames the key → 50 consumer teams fail silently in prod.${RESET}"
  echo
  echo -e "  ${BOLD}Solution: XRD status fields as a versioned, explicit API contract.${RESET}"
  echo -e "  Breaking ${CYAN}status.endpoint${RESET} is a breaking change — caught in CI, not in prod."
}

# ── Phase 1: Show the XRD contract ───────────────────────────────────────────
phase1() {
  header "Act 1 — The XRD Contract"

  step "SQLInstance XRD status fields (the published contract):"
  run "kubectl get xrd sqlinstances.azure.platform.upbound.io -o yaml | yq '.spec.versions[0].schema.openAPIV3Schema.properties.status.properties | pick([\"endpoint\", \"port\"])'"

  echo
  step "AppDatabase XRD — only coupling to Infra is sqlInstanceRef.name:"
  run "kubectl get xrd appdatabases.azure.platform.upbound.io -o yaml | yq '.spec.versions[0].schema.openAPIV3Schema.properties.spec.properties.parameters.properties.sqlInstanceRef'"

  ok "Contract fields: status.endpoint + status.port. That's the boundary."
}

# ── Phase 2: Team Infra — observe Network + SQLInstance ──────────────────────
phase2() {
  header "Act 2 — Team Infra: Network + SQLInstance"

  step "Network XR (${E2E_NETWORK}) — already Ready:"
  run "kubectl get network ${E2E_NETWORK} -n ${E2E_NS}"

  pause

  step "Tracing SQLInstance/${E2E_SQLINSTANCE}…"
  run "crossplane beta trace SQLInstance/${E2E_SQLINSTANCE} --namespace ${E2E_NS}" || true

  pause

  step "Live SQLInstance — spec + contract status fields:"
  run "kubectl get sqlinstance ${E2E_SQLINSTANCE} -n ${E2E_NS} -o yaml | yq 'pick([\"spec\", \"status\"])'"
}

# ── Phase 3: Team App — observe AppDatabase ───────────────────────────────────
phase3() {
  header "Act 3 — Team App: AppDatabase"

  step "Tracing AppDatabase/${E2E_APPDATABASE}…"
  echo
  echo -e "  ${BOLD}3-phase reconciliation:${RESET}"
  echo -e "  Phase 1  required-resource: SQLInstance by name  →  not found? READY_FALSE, return"
  echo -e "  Phase 2  required-resource: infra connection secret  →  empty? READY_FALSE, return"
  echo -e "  Phase 3  endpoint available  →  create Secret / ProviderConfig / Database / User / Grant"
  echo -e "  ${YELLOW}No polling. Crossplane's reconciler loop IS the retry mechanism.${RESET}"
  echo
  run "crossplane beta trace AppDatabase/${E2E_APPDATABASE} --namespace ${E2E_NS}" || true

  pause

  step "Derived mysql-creds secret keys:"
  run "kubectl get secret ${E2E_MYSQL_CREDS} -n ${E2E_NS} -o yaml | yq '.data | keys'"
}

# ── Phase 4: Verify the MySQL connection ──────────────────────────────────────
phase4() {
  header "Act 4 — Verify the MySQL Connection"

  step "Extracting endpoint from derived secret (${E2E_MYSQL_CREDS})…"
  run "kubectl get secret ${E2E_MYSQL_CREDS} -n ${E2E_NS} -o jsonpath='{.data.endpoint}' | base64 -d"
  HOST=$(kubectl get secret "${E2E_MYSQL_CREDS}" -n "${E2E_NS}" -o jsonpath='{.data.endpoint}' | base64 -d)
  echo

  step "Connecting to MySQL as orders-svc…"
  echo -e "${BOLD}\$ mysql -h ${HOST} -u orders-svc --ssl orders${RESET}"
  PASS=$(kubectl get secret "${E2E_APP_USER_PW_SECRET}" -n "${E2E_NS}" -o jsonpath='{.data.password}' | base64 -d)
  mysql -h "${HOST}" -u orders-svc -p"${PASS}" --ssl orders <<'SQL'
SELECT CURRENT_USER();
SHOW GRANTS FOR CURRENT_USER();
SQL
}

# ── Phase 5: Contract test (offline) ──────────────────────────────────────────
phase5() {
  header "Act 5 — Contract Test (no cluster required)"

  step "Running composition test — validates XRD contract in CI:"
  run "up test run tests/test-appdatabase"

  ok "Contract test passed."
}

# ── Phase 6: Break the contract → red → fix → green ──────────────────────────
phase6() {
  local test_file="tests/test-appdatabase/main.py"

  header "Act 6 — Break the Contract"

  echo "  Team Infra removes status.endpoint from the SQLInstance XRD."
  echo "  The composition enters Phase 3 without an endpoint → READY_FALSE."
  echo "  The derived secret is never created → assertion fails."
  echo
  pause

  step "Removing status.endpoint from the SQLInstance fixture…"
  run "sed -i '' 's/endpoint=_ENDPOINT,/# endpoint=_ENDPOINT,/' ${test_file}"

  pause

  step "Running contract test — expect failure:"
  run "up test run ${test_file%/*}" || true

  pause

  header "Fix the Contract"

  step "Team Infra restores status.endpoint…"
  run "git restore ${test_file}"

  pause

  step "Running contract test — expect green:"
  run "up test run ${test_file%/*}"

  ok "Contract test green. CI gate holds."
}

# ── Entrypoint ────────────────────────────────────────────────────────────────
main() {
  local phase="${1:-all}"

  case "${phase}" in
    0)    phase0 ;;
    1)    phase1 ;;
    2)    phase2 ;;
    3)    phase3 ;;
    4)    phase4 ;;
    5)    phase5 ;;
    6)    phase6 ;;
    all)
      phase0; pause
      phase1; pause
      phase2; pause
      phase3; pause
      phase4; pause
      phase5; pause
      phase6
      ;;
    *)
      echo "Usage: $0 [0|1|2|3|4|5|6|all]"
      exit 1
      ;;
  esac
}

main "$@"
