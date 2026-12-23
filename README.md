# tf-drift-guard

Erkennt Drift zwischen Terraform-State und echter Cloud-Infrastruktur, per GitHub Actions,
für AWS und Azure. Login per OIDC, ohne gespeicherte Cloud-Secrets.

> Status: erste Version. Annahmen sind unten unter [Annahmen](#annahmen) markiert.

## Was ist Drift?

Terraform kennt drei Sichten auf eine Ressource:

1. **Code**: was in den `.tf`-Dateien steht (Soll).
2. **State**: was Terraform beim letzten `apply` gesehen hat.
3. **Realität**: was gerade tatsächlich in AWS oder Azure existiert.

**Drift** heißt: Realität und State laufen auseinander, weil jemand oder etwas die
Infrastruktur außerhalb von Terraform geändert hat. Typische Ursachen:

- Hotfix im Portal oder in der Konsole ("nur kurz Port 22 öffnen")
- Skripte, andere Tools oder Cloud-Automatismen (Auto-Scaling, Policies, Defender)
- Gelöschte Ressourcen
- Zweite Pipeline, die dieselben Ressourcen verwaltet

Warum das wehtut:

- **Sicherheit**: Eine geöffnete Firewall-Regel oder ein öffentlicher Bucket bleibt unbemerkt.
- **Überraschungen**: Der nächste `apply` dreht die Handänderung kommentarlos zurück,
  oder bricht ab.
- **Vertrauensverlust**: Der Code beschreibt nicht mehr, was läuft.

## Wie wird Drift erkannt?

```bash
terraform plan -refresh-only -detailed-exitcode
```

- `-refresh-only` vergleicht nur **State mit Realität**. Code-Änderungen, die noch nicht
  ausgerollt sind, tauchen nicht auf. So bleibt das Signal sauber: Was hier erscheint,
  hat jemand außerhalb von Terraform geändert.
- `-detailed-exitcode` liefert:

  | Exit-Code | Bedeutung |
  |---|---|
  | 0 | Keine Änderungen |
  | 1 | Fehler |
  | 2 | Änderungen gefunden |

Exit 2 allein reicht nicht: Er kommt auch, wenn sich nur Outputs ändern. Deshalb wertet
`scripts/detect-drift.sh` zusätzlich `terraform show -json` aus. Drift ist jeder Eintrag in
`resource_drift`, dessen Aktion nicht `no-op` oder `read` ist.

Der normale `terraform plan` (ohne `-refresh-only`) vermischt Drift mit geplanten Code-Änderungen.
Er ist für Drift-Erkennung ungeeignet.

## Architektur

```mermaid
flowchart LR
  cron[Cron / manuell] --> wf[drift-detect.yml<br/>reusable Workflow]
  wf --> oidc{OIDC-Login}
  oidc -->|IAM Role| aws[(AWS)]
  oidc -->|Federated Credential| az[(Azure)]
  wf --> plan[detect-drift.sh<br/>plan -refresh-only]
  plan --> json[plan.json]
  json --> cls[Einstufung<br/>low / medium / high]
  cls --> issue[GitHub-Issue pro Stack]
  json --> art[Artefakt<br/>drift.tfplan, plan.json, Report]
  art --> heal[Self-Healing<br/>Revert- oder Accept-PR]
```

| Baustein | Ort | Stand |
|---|---|---|
| Reusable Workflow | `.github/workflows/drift-detect.yml` | fertig |
| Plan + Drift-Auswertung | `scripts/detect-drift.sh` | fertig |
| Beispiel-Stacks | `examples/aws`, `examples/azure` | fertig |
| Cron-Beispiel | `.github/workflows/drift-schedule.yml` | fertig |
| Tests ohne Cloud | `tests/e2e/aws-moto` | fertig |
| Einstufung, Report, Issues | `drift_guard/`, `.github/actions/classify` | fertig, siehe `docs/severity.md` |
| Self-Healing | `drift_guard/remediation/`, `drift-remediate.yml`, `drift-revert-apply.yml` | fertig, siehe `docs/self-healing.md` |

Ohne die Einstufung läuft der Workflow trotzdem: Er meldet Drift dann ohne Schweregrad
(`max-severity: unknown`) und legt kein Issue an.

## Schnellstart

Im Repo mit dem Terraform-Code `.github/workflows/drift.yml` anlegen:

```yaml
name: drift
on:
  schedule:
    - cron: "17 5 * * *"   # täglich 05:17 UTC
  workflow_dispatch:

permissions:
  contents: read

jobs:
  network-aws:
    permissions:
      contents: read
      id-token: write   # OIDC
      issues: write     # Drift-Issues
    uses: mahennig/tf-drift-guard/.github/workflows/drift-detect.yml@main
    with:
      working-directory: infra/network
      stack-name: network-prod
      cloud: aws
      aws-role-arn: ${{ vars.DRIFT_AWS_ROLE_ARN }}
      aws-region: eu-central-1
      backend-config-file: backend.hcl

  platform-azure:
    permissions:
      contents: read
      id-token: write
      issues: write
    uses: mahennig/tf-drift-guard/.github/workflows/drift-detect.yml@main
    with:
      working-directory: infra/platform
      cloud: azure
      azure-client-id: ${{ vars.DRIFT_AZURE_CLIENT_ID }}
      azure-tenant-id: ${{ vars.DRIFT_AZURE_TENANT_ID }}
      azure-subscription-id: ${{ vars.DRIFT_AZURE_SUBSCRIPTION_ID }}
      backend-config-file: backend.hcl
```

OIDC einrichten: [docs/oidc-setup.md](docs/oidc-setup.md).
Drift automatisch per PR zurücksetzen oder übernehmen: [docs/self-healing.md](docs/self-healing.md).

Viele Stacks: einen Job pro Stack, oder eine Matrix über eine Liste von Verzeichnissen.

### Inputs

| Input | Pflicht | Default | Zweck |
|---|---|---|---|
| `working-directory` | ja | | Stack-Verzeichnis |
| `cloud` | ja | | `aws`, `azure` oder `none` |
| `stack-name` | | `working-directory` | Name für Issue und Artefakt |
| `terraform-version` | | `~1.17.0` | Version für `setup-terraform` |
| `backend-config-file` | | | `-backend-config`, relativ zum Stack |
| `var-file` | | | `-var-file`, relativ zum Stack |
| `aws-role-arn`, `aws-region` | bei AWS | `eu-central-1` | OIDC-Rolle |
| `azure-client-id`, `azure-tenant-id`, `azure-subscription-id` | bei Azure | | OIDC-Identität |
| `create-issue` | | `true` | Issue pro Stack pflegen |
| `fail-on-drift` | | `false` | Job bei Drift rot färben |
| `upload-artifacts` | | `true` | Plan und Report als Artefakt |
| `runs-on` | | `ubuntu-latest` | Runner |
| `tool-repository`, `tool-ref` | | dieses Repo, `main` | Version von drift-guard |

### Outputs

`drift-detected`, `drift-count`, `max-severity`, `artifact-name` (Schema: `drift-<stack>`).

## Tests ohne Cloud

Für AWS läuft der Beispiel-Stack gegen [Moto](https://github.com/getmoto/moto), einen lokalen
AWS-Emulator (Open Source, kein Account, kein Token):

```bash
pip install -r tests/e2e/aws-moto/requirements.txt
tests/e2e/aws-moto/run.sh
```

Der Test:

1. legt `examples/aws` mit einem Override (`moto_override.tf`) an: lokaler State, Endpunkte auf Moto
2. prüft, dass direkt danach **kein** Drift gemeldet wird
3. ändert per boto3 Tags, Public-Access-Block und einen SSM-Parameter, wie ein Mensch in der Konsole
4. prüft, dass genau diese drei Ressourcen als Drift erkannt werden
5. stuft sie ein und erwartet `high` (Public-Access-Block), `medium` (SSM), `low` (Tags)
6. setzt den Drift zurück, mit denselben Befehlen wie `drift-remediate.yml` und `drift-revert-apply.yml`
7. prüft, dass danach kein Drift mehr gemeldet wird

Er nutzt dasselbe `scripts/detect-drift.sh` wie der Workflow, testet also den echten Pfad.

Für Azure gibt es keinen brauchbaren ARM-Emulator. Dort decken Unit-Tests mit
Fixture-Plan-JSONs die Auswertung ab (`tests/test_classify.py`, `tests/remediation/`). `terraform validate`
prüft den Azure-Stack syntaktisch.

CI (`.github/workflows/ci.yml`) führt bei jedem PR aus: `terraform fmt`, `terraform validate`,
`shellcheck`, `actionlint`, Unit-Tests und den Moto-Test.

## Repo-Struktur

```
.github/workflows/
  drift-detect.yml     reusable Workflow (das Produkt)
  drift-remediate.yml  Self-Healing: Revert- oder Accept-PR
  drift-revert-apply.yml  Apply nach dem Merge eines Revert-PRs
  drift-schedule.yml   Cron-Beispiel für die Beispiel-Stacks
  ci.yml               Tests ohne Cloud
scripts/detect-drift.sh
examples/aws/          S3-Bucket, Public-Access-Block, SSM-Parameter
examples/azure/        Resource Group, Storage Account, NSG
tests/e2e/aws-moto/    E2E-Test gegen Moto
drift_guard/           Einstufung, Issues, Remediation (Python, nur Standardbibliothek)
docs/                  OIDC, Schweregrade, Report-Format, Self-Healing
```

## Annahmen

Bewusst getroffen, bitte prüfen:

- **[A1] Nur Refresh-only.** Ungeplante Code-Änderungen gelten nicht als Drift.
- **[A2] Cron täglich 05:17 UTC** im Beispiel. Häufiger geht, kostet Runner-Minuten und API-Calls.
- **[A3] State-Locking bleibt an.** Der Check hält den Lock kurz. Kollidiert das mit
  Deploy-Pipelines, wäre `-lock=false` möglich (liest dann evtl. einen halb geschriebenen State).
- **[A4] Artefakte enthalten Klartextwerte.** Plan-Dateien speichern auch `sensitive`-Werte.
  Default `upload-artifacts: true`, weil Self-Healing den Plan braucht. In öffentlichen Repos abschalten.
- **[A5] Backend-Konfiguration per Datei** (`backend.hcl` im Stack). Keine Backend-Werte als Inputs.
- **[A6] Azure ohne `azure/login`.** Provider und Backend nutzen `ARM_USE_OIDC` direkt.
  Wer im Stack `az`-CLI braucht (z. B. `local-exec`), muss `azure/login` ergänzen.
- **[A7] Provider-Versionen:** AWS `~> 6.0`, AzureRM `~> 4.0` (5.x noch nicht getestet).
- **[A8] Action-Versionen** sind auf Major-Tags gepinnt (`@v7` usw.). Für Produktion auf SHAs pinnen.
- **[A9] Scheinbar-Drift direkt nach `apply`.** Manche Attribute füllt der Provider erst beim
  nächsten Refresh (z. B. `aws_s3_bucket.versioning`). Der erste Check nach einem Apply kann
  dadurch Drift melden. Der E2E-Test gleicht das mit einem `apply -refresh-only` aus.
  Für echte Stacks gehört so etwas als Ignore-Regel in die Einstufung.
- **[A10] OpenTofu** sollte funktionieren (`TF_BIN=tofu` im Skript), der Workflow installiert aber nur Terraform.

## Grenzen

- Erkennt nur Drift bei Ressourcen, die im State stehen. Komplett manuell angelegte
  Ressourcen (nie importiert) sieht Terraform nicht.
- Attribute, die der Provider nicht liest oder die per `ignore_changes` ausgeblendet sind,
  bleiben unsichtbar.
- Ein Check pro Stack braucht Lesezugriff auf alle Ressourcen des Stacks.

## Lizenz

[Apache License 2.0](LICENSE)
