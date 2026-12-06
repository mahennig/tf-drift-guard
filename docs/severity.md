# Drift-Einstufung nach Schweregrad

## Worum geht es?

**Drift** heißt: Die echte Cloud-Infrastruktur weicht vom Terraform-Code ab.
Typische Ursachen sind Klicks im Portal, Hotfixes per CLI, Skripte anderer Teams
oder Automatismen des Cloud-Anbieters (z. B. Policies, die Tags setzen).

Nicht jeder Drift ist gleich gefährlich. Ein fehlendes Kosten-Tag ist ärgerlich.
Eine Security-Group-Regel, die Port 22 für `0.0.0.0/0` öffnet, ist ein
Sicherheitsvorfall. Die Einstufung sorgt dafür, dass

- kritischer Drift sofort sichtbar wird (Issue mit Label `drift:high`),
- harmloser Drift automatisch zurückgesetzt werden kann (Self-Healing nur bei `low`),
- es pro Stack genau **ein** Issue gibt, das bei jedem Lauf aktualisiert wird.

## Ablauf

```
terraform plan -detailed-exitcode -out=plan.out   # Exit 2 = Änderungen
terraform show -json plan.out > plan.json
python -m drift_guard classify --plan plan.json --stack aws/prod --github-issue
```

Das Tool liest das JSON-Planformat von Terraform/OpenTofu. Es braucht keinen
Cloud-Zugang, nur die JSON-Datei. Deshalb lässt es sich komplett mit
Fixture-Plänen testen (siehe unten).

Zwei Quellen im Plan-JSON:

| Quelle | Feld | Wann |
|---|---|---|
| `changes` (Default) | `resource_changes` | Normaler `terraform plan`. Zeigt, was `apply` tun würde, um den Code durchzusetzen. Bei unverändertem Code ist das der Drift. |
| `drift` | `resource_drift` | `terraform plan -refresh-only`. Zeigt, was sich außerhalb von Terraform geändert hat. |
| `both` | beide | Je Ressource gilt die höhere Einstufung. |

## Regeln

Die Regeln werden in dieser Reihenfolge geprüft. Die höchste Stufe gewinnt.

| Stufe | Regel |
|---|---|
| **high** | Aktion enthält `delete` (Löschung oder Replace). |
| **high** | Aktion ist nur `create`: Die Ressource fehlt in der Cloud. *(Annahme, siehe unten)* |
| **high** | Ressourcentyp ist sicherheitsrelevant: Security Groups, NACLs, IAM (`aws_iam_*`), Bucket-/KMS-Policies, NSGs und NSG-Regeln, Azure Firewall, Role Assignments/Definitions, Managed Identities, Key-Vault-Access-Policies, `azuread_*`. |
| **high** | Ein sicherheitsrelevantes Attribut ändert sich an einer beliebigen Ressource, z. B. `vpc_security_group_ids`, `ingress`, `egress`, `policy`, `assume_role_policy`, `iam_instance_profile`, `publicly_accessible`, `public_network_access_enabled`, `network_rules`, `identity`. |
| **low** | Nur `update`, und alle geänderten Attribute sind `tags` oder `tags_all`. |
| **medium** | Jedes andere `update`, z. B. VM-Größe, Versioning, Scaling. |
| – | `no-op` und `read` (Data Sources) werden ignoriert. |

Die vollständigen Listen stehen in `drift_guard/classify.py`
(`HIGH_RISK_TYPES`, `HIGH_RISK_ATTRIBUTES`, `LOW_RISK_ATTRIBUTES`).
Eigene Ergänzungen ohne Code-Änderung:

```
python -m drift_guard classify ... --extra-high-type 'aws_s3_*' --extra-high-attr encryption
```

## Issue pro Stack

Mit `--github-issue` (bzw. `github-issue: true` in der Action) pflegt das Tool ein
Issue pro Stack. Es findet das Issue über einen unsichtbaren Marker im Body
(`<!-- drift-guard:stack=NAME -->`) und das Label `drift`.

| Situation | Aktion |
|---|---|
| Drift, kein Issue | Issue anlegen, Labels `drift` und `drift:<stufe>` |
| Drift, Issue offen | Titel, Body und Stufen-Label aktualisieren. Fremde Labels bleiben. |
| Drift, Issue geschlossen | Issue wieder öffnen und aktualisieren |
| Kein Drift, Issue offen | Kommentar „Kein Drift mehr“ und schließen |
| Kein Drift, kein offenes Issue | nichts |

Benötigte Rechte im Workflow: `issues: write`.

## GitHub Action

```yaml
- id: drift
  uses: ./.drift-guard/.github/actions/classify   # oder <owner>/tf-drift-guard/.github/actions/classify@<ref>
  with:
    plan-json: plan.json
    stack-name: aws/prod-network
    github-issue: "true"
    # fail-on: high        # optional: Job rot färben ab dieser Stufe
- if: steps.drift.outputs.max-severity == 'low'
  run: echo "Kandidat für Self-Healing"
```

Outputs: `drift-detected`, `max-severity`, `report-path`, `issue-number`.
Der Markdown-Bericht landet zusätzlich in der Job-Zusammenfassung.
Das Report-Format ist in [report-schema.md](report-schema.md) beschrieben.

## Tests ohne Cloud

```
python -m unittest discover -s tests -t .
```

- `tests/fixtures/*.json` sind Plan-JSONs im Format von `terraform show -json`
  (AWS und Azure: nur Tags, Security Group, NSG, IAM, Löschung, Replace, kein Drift).
- `tests/test_github_issue.py` prüft Anlegen, Aktualisieren, Schließen und
  Wiedereröffnen gegen einen GitHub-Fake im Speicher. Es gibt keine Netzwerkaufrufe.

Neuen Fall testen: echten Plan erzeugen (`terraform show -json plan.out`),
Secrets entfernen, unter `tests/fixtures/` ablegen und einen Test ergänzen.

## Annahmen (v1)

- **`create` = high.** Im Drift-Lauf ist der Code unverändert. Ein geplantes
  `create` heißt dann, dass jemand die Ressource gelöscht hat. Läuft das Tool
  auf einem PR mit neuem Code, ist das zu streng.
- **Die Listen sind nicht vollständig.** Sie decken gängige AWS- und Azure-Typen ab.
  Andere Provider (Google, Kubernetes) fallen auf die allgemeinen Regeln zurück.
- **Nur Top-Level-Attribute.** `ingress[0].cidr_blocks` zählt als `ingress`.
- **Fixtures sind handgeschrieben** nach dem dokumentierten Planformat 1.2.
  Sie sollten bei Gelegenheit durch echte, bereinigte Pläne ergänzt werden.
- **Sensitive Werte** (`before_sensitive`/`after_sensitive`) werden nicht
  ausgewertet. Terraform schreibt sie trotzdem im Klartext ins Plan-JSON.
  Den Report und das Plan-Artefakt deshalb nicht öffentlich ablegen.
- **Issue-Erkennung braucht das Label `drift`.** Entfernt jemand es manuell,
  entsteht beim nächsten Lauf ein neues Issue.
- **Keine Stufe `critical`.** Höchste Stufe ist `high`.
