#!/usr/bin/env bash
# End-to-End-Test ohne Cloud: examples/aws gegen einen lokalen Moto-Server.
#
#   1. Stack anwenden
#   2. Drift-Prüfung -> erwartet: kein Drift
#   3. Drift außerhalb von Terraform erzeugen (mutate.py)
#   4. Drift-Prüfung -> erwartet: genau die drei manipulierten Ressourcen
#
# Voraussetzungen: terraform, jq, python3 mit `moto[server]` und `boto3`.
# Startet Moto selbst, außer MOTO_URL zeigt auf einen laufenden Server.
set -euo pipefail

repo_root="$(cd "$(dirname "$0")/../../.." && pwd)"
here="$repo_root/tests/e2e/aws-moto"
python="${PYTHON:-python3}"
export TF_IN_AUTOMATION=1

work="$(mktemp -d)"
moto_pid=""
cleanup() {
  [[ -n "$moto_pid" ]] && kill "$moto_pid" 2>/dev/null || true
  rm -rf "$work"
}
trap cleanup EXIT

if [[ -z "${MOTO_URL:-}" ]]; then
  "$python" -m moto.server -H 127.0.0.1 -p 5000 >"$work/moto.log" 2>&1 &
  moto_pid=$!
  export MOTO_URL="http://127.0.0.1:5000"
fi
for _ in $(seq 1 30); do
  curl -sf "$MOTO_URL/moto-api/" >/dev/null && break
  sleep 1
done
curl -sf "$MOTO_URL/moto-api/" >/dev/null || { echo "Moto startet nicht"; cat "$work/moto.log" || true; exit 1; }

stack="$work/stack"
mkdir -p "$stack"
cp "$repo_root"/examples/aws/*.tf "$stack/"
cp "$here/moto_override.tf" "$stack/"

fail() { echo "FAIL: $*" >&2; exit 1; }

echo "== 1. Apply"
(cd "$stack" && terraform init -input=false -no-color >/dev/null \
  && terraform apply -auto-approve -input=false -no-color >/dev/null)
# Einige Attribute werden erst beim nächsten Refresh befüllt (z. B.
# aws_s3_bucket.versioning, das von aws_s3_bucket_versioning gesetzt wird).
# Ein Refresh-only-Apply schreibt diese Werte einmal in den State, sonst
# meldet der erste Check Scheinbar-Drift. In echten Pipelines passiert das
# durch den nächsten regulären Plan/Apply.
(cd "$stack" && terraform apply -refresh-only -auto-approve -input=false -no-color >/dev/null)
bucket="$(cd "$stack" && terraform output -raw bucket_name)"
parameter="$(cd "$stack" && terraform output -raw ssm_parameter_name)"

echo "== 2. Drift-Prüfung ohne Änderung"
gh_out="$work/gh_output_clean"
: >"$gh_out"
SKIP_INIT=true OUT_DIR="$work/clean" GITHUB_OUTPUT="$gh_out" \
  "$repo_root/scripts/detect-drift.sh" "$stack"
grep -qx 'drift-detected=false' "$gh_out" || fail "Drift ohne Änderung gemeldet"

echo "== 3. Drift erzeugen"
"$python" "$here/mutate.py" "$bucket" "$parameter"

echo "== 4. Drift-Prüfung nach Änderung"
gh_out="$work/gh_output_drift"
: >"$gh_out"
SKIP_INIT=true OUT_DIR="$work/drift" GITHUB_OUTPUT="$gh_out" \
  "$repo_root/scripts/detect-drift.sh" "$stack"
grep -qx 'drift-detected=true' "$gh_out" || fail "Drift nicht erkannt"
grep -qx 'plan-exitcode=2' "$gh_out" || fail "Exit-Code 2 erwartet"

expected=$'aws_s3_bucket.data\naws_s3_bucket_public_access_block.data\naws_ssm_parameter.app_config'
actual="$(sort "$work/drift/drift-addresses.txt")"
[[ "$actual" == "$expected" ]] || fail "Erwartet:
$expected
Gefunden:
$actual"

# Plan-JSON für weitere Tests (z. B. Schweregrad-Einstufung) aufheben.
if [[ -n "${E2E_ARTIFACT_DIR:-}" ]]; then
  mkdir -p "$E2E_ARTIFACT_DIR"
  cp "$work/drift/plan.json" "$E2E_ARTIFACT_DIR/aws-moto-plan.json"
fi

# Wenn das Einstufungs-Paket vorhanden ist, auch die Kette dahinter prüfen.
if [[ -f "$repo_root/drift_guard/__main__.py" ]]; then
  echo "== 5. Einstufung"
  (cd "$repo_root" && "$python" -m drift_guard classify \
    --plan "$work/drift/plan.json" --stack e2e-aws-moto --source drift \
    --output "$work/drift/drift-report.json")
  # Gelockerter Public-Access-Block muss als high eingestuft werden.
  severity="$(jq -r .max_severity "$work/drift/drift-report.json")"
  [[ "$severity" == "high" ]] || fail "max_severity: erwartet high, gefunden $severity"
  jq -r '.findings[] | "  \(.severity)\t\(.address)"' "$work/drift/drift-report.json"
  [[ -n "${E2E_ARTIFACT_DIR:-}" ]] && cp "$work/drift/drift-report.json" "$E2E_ARTIFACT_DIR/aws-moto-drift-report.json"
fi

echo "OK: Drift erkannt in:"
sed 's/^/  - /' "$work/drift/drift-addresses.txt"
