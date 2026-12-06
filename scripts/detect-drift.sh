#!/usr/bin/env bash
# Führt eine Refresh-only-Drift-Prüfung für ein Terraform-Verzeichnis aus.
#
# Nutzung: detect-drift.sh <working-directory>
#
# Umgebungsvariablen (alle optional):
#   TF_BIN               Terraform-Binary (Default: terraform; `tofu` geht auch)
#   BACKEND_CONFIG_FILE  Datei für `terraform init -backend-config=...`
#   VAR_FILE             Datei für `terraform plan -var-file=...`
#   SKIP_INIT            "true" überspringt `terraform init`
#   OUT_DIR              Zielordner für Artefakte (Default: <working-directory>)
#
# Ergebnis:
#   <OUT_DIR>/drift.tfplan   Binärer Plan (für spätere Remediation)
#   <OUT_DIR>/plan.json      `terraform show -json` des Plans
#   <OUT_DIR>/drift-addresses.txt  Adressen der gedrifteten Ressourcen
#   Exit 0 bei "kein Drift" und "Drift", Exit 1 bei Fehlern.
#   In GitHub Actions zusätzlich Outputs in $GITHUB_OUTPUT:
#     plan-exitcode, drift-detected, drift-count, plan-json
set -euo pipefail

workdir="${1:?working-directory fehlt}"
tf="${TF_BIN:-terraform}"
out_dir="${OUT_DIR:-$workdir}"
mkdir -p "$out_dir"
out_dir="$(cd "$out_dir" && pwd)"

cd "$workdir"

if [[ "${SKIP_INIT:-false}" != "true" ]]; then
  init_args=(-input=false -no-color)
  if [[ -n "${BACKEND_CONFIG_FILE:-}" ]]; then
    init_args+=("-backend-config=${BACKEND_CONFIG_FILE}")
  fi
  "$tf" init "${init_args[@]}"
fi

plan_args=(
  -refresh-only
  -detailed-exitcode
  -input=false
  -no-color
  -out="${out_dir}/drift.tfplan"
)
if [[ -n "${VAR_FILE:-}" ]]; then
  plan_args+=("-var-file=${VAR_FILE}")
fi

# -detailed-exitcode: 0 = keine Änderung, 1 = Fehler, 2 = Änderungen.
set +e
"$tf" plan "${plan_args[@]}"
plan_rc=$?
set -e

if [[ $plan_rc -eq 1 ]]; then
  echo "::error::terraform plan ist fehlgeschlagen (exit 1)." >&2
  [[ -n "${GITHUB_OUTPUT:-}" ]] && echo "plan-exitcode=1" >>"$GITHUB_OUTPUT"
  exit 1
fi

"$tf" show -json "${out_dir}/drift.tfplan" >"${out_dir}/plan.json"

# Exit 2 heißt nur "irgendetwas ändert sich". Bei -refresh-only zählt das
# auch für geänderte Outputs. Echter Drift steht in `resource_drift`.
# `no-op`/`read` sind kein Drift.
jq -r '
  [.resource_drift // [] | .[]
   | select((.change.actions // []) | any(. != "no-op" and . != "read"))
   | .address] | .[]' "${out_dir}/plan.json" >"${out_dir}/drift-addresses.txt"

drift_count=$(grep -c . "${out_dir}/drift-addresses.txt" || true)
drift_detected=false
[[ $drift_count -gt 0 ]] && drift_detected=true

echo "plan-exitcode=${plan_rc} drift-detected=${drift_detected} drift-count=${drift_count}"
if [[ $drift_count -gt 0 ]]; then
  echo "Gedriftete Ressourcen:"
  sed 's/^/  - /' "${out_dir}/drift-addresses.txt"
fi

if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  {
    echo "plan-exitcode=${plan_rc}"
    echo "drift-detected=${drift_detected}"
    echo "drift-count=${drift_count}"
    echo "plan-json=${out_dir}/plan.json"
  } >>"$GITHUB_OUTPUT"
fi
