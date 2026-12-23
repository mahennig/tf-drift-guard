# OIDC-Setup: Login ohne gespeicherte Secrets

GitHub Actions stellt jedem Job ein kurzlebiges OIDC-Token aus (`id-token: write`).
AWS und Azure vertrauen diesem Token und tauschen es gegen temporäre Cloud-Credentials.
Im Repo liegen danach nur IDs (Rollen-ARN, Client-ID, Tenant-ID), keine Schlüssel.

Platzhalter unten: `OWNER/REPO` ist das Repo, das den Workflow **aufruft**
(nicht `tf-drift-guard`). Der `sub`-Claim im Token gehört immer zum Aufrufer.

## Welcher `sub`-Claim?

| Auslöser | `sub` |
|---|---|
| `schedule` und `workflow_dispatch` auf `main` | `repo:OWNER/REPO:ref:refs/heads/main` |
| Job mit `environment: drift` | `repo:OWNER/REPO:environment:drift` |
| `drift-revert-apply.yml` (Environment `drift-remediation`) | `repo:OWNER/REPO:environment:drift-remediation` |
| Pull Request | `repo:OWNER/REPO:pull_request` (für Drift-Checks nicht nötig) |

Annahme: Drift-Checks laufen nur per Cron oder manuell auf `main`. Deshalb vertrauen
die Beispiele unten genau `ref:refs/heads/main`.

## AWS

### 1. OIDC-Provider anlegen (einmal pro Account)

```bash
aws iam create-open-id-connect-provider \
  --url https://token.actions.githubusercontent.com \
  --client-id-list sts.amazonaws.com
```

AWS prüft den Thumbprint für GitHub inzwischen selbst. Falls die CLI einen verlangt,
kann ein beliebiger gültiger Wert übergeben werden.

### 2. Rolle mit Trust Policy

`trust-policy.json`:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Federated": "arn:aws:iam::ACCOUNT_ID:oidc-provider/token.actions.githubusercontent.com"
      },
      "Action": "sts:AssumeRoleWithWebIdentity",
      "Condition": {
        "StringEquals": {
          "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
          "token.actions.githubusercontent.com:sub": "repo:OWNER/REPO:ref:refs/heads/main"
        }
      }
    }
  ]
}
```

```bash
aws iam create-role --role-name drift-guard-reader \
  --assume-role-policy-document file://trust-policy.json
aws iam attach-role-policy --role-name drift-guard-reader \
  --policy-arn arn:aws:iam::aws:policy/ReadOnlyAccess
```

### 3. Zugriff auf den State

Ein Refresh-only-Plan liest den State und setzt beim Locking eine Lock-Datei.
Minimal (S3-Backend mit `use_lockfile = true`):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Effect": "Allow", "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::my-tfstate-bucket" },
    { "Effect": "Allow", "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::my-tfstate-bucket/drift-guard/*" },
    { "Effect": "Allow", "Action": ["s3:PutObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::my-tfstate-bucket/drift-guard/*.tflock" }
  ]
}
```

Bei KMS-verschlüsseltem State zusätzlich `kms:Decrypt` auf den Key.

### 4. Im Repo hinterlegen

Repository-Variable `DRIFT_AWS_ROLE_ARN = arn:aws:iam::ACCOUNT_ID:role/drift-guard-reader`.

## Azure

### 1. App-Registrierung und Federated Credential

```bash
APP_ID=$(az ad app create --display-name drift-guard-reader --query appId -o tsv)
az ad sp create --id "$APP_ID"

az ad app federated-credential create --id "$APP_ID" --parameters '{
  "name": "github-main",
  "issuer": "https://token.actions.githubusercontent.com",
  "subject": "repo:OWNER/REPO:ref:refs/heads/main",
  "audiences": ["api://AzureADTokenExchange"]
}'
```

Alternativ eine User-Assigned Managed Identity mit Federated Credential. Das spart die
App-Registrierung und funktioniert genauso (`azure-client-id` ist dann die Client-ID der Identity).

### 2. Rollen

```bash
SUB_ID=<subscription-id>
az role assignment create --assignee "$APP_ID" --role Reader \
  --scope "/subscriptions/$SUB_ID"

# State-Container: Lesen und Lease (Locking)
az role assignment create --assignee "$APP_ID" \
  --role "Storage Blob Data Contributor" \
  --scope "/subscriptions/$SUB_ID/resourceGroups/rg-tfstate/providers/Microsoft.Storage/storageAccounts/sttfstate123/blobServices/default/containers/tfstate"
```

`Reader` reicht nicht für alle Ressourcentypen. Manche Provider-Reads brauchen
Listen-Aktionen mit Schlüsselzugriff (z. B. `listKeys` beim Storage Account).
Annahme: Wo ein Read daran scheitert, wird eine eigene Rolle mit genau diesen Aktionen ergänzt,
statt `Contributor` zu vergeben.

### 3. Im Repo hinterlegen

Repository-Variablen:

- `DRIFT_AZURE_CLIENT_ID`
- `DRIFT_AZURE_TENANT_ID`
- `DRIFT_AZURE_SUBSCRIPTION_ID`

Der Workflow setzt daraus `ARM_USE_OIDC=true` und `ARM_*`. Provider und Backend holen
sich das GitHub-Token selbst. `azure/login` ist nicht nötig, solange kein `az`-CLI-Aufruf gebraucht wird.

## Härtung (optional)

- Den reusable Workflow auf einen Tag oder SHA pinnen (`uses: ...@v1` und `tool-ref`).
  Per angepasster OIDC-Claim-Vorlage des Repos kann `job_workflow_ref` in den `sub` aufgenommen
  werden. Dann vertraut die Cloud nur Tokens aus genau diesem Workflow.
- Drift-Checks in einem GitHub-Environment laufen lassen und dem Environment vertrauen
  statt dem Branch.
- Die Lese-Rolle strikt von der Rolle für Self-Healing (Schreibrechte) trennen.
