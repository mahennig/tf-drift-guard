# Self-Healing

Drift heißt: die echte Infrastruktur weicht vom Terraform-State bzw. Code ab, weil jemand
in der Konsole, per CLI oder über ein anderes Tool etwas geändert hat. Self-Healing
entscheidet, welche Seite gewinnt, und setzt das über Pull Requests um.

## Modi

| Modus | Wahrheit | Was passiert | Apply |
|---|---|---|---|
| `revert` (Default) | Code | PR mit Revert-Marker `.drift-guard/revert/<stack>.json` und dem gezielten Plan im PR-Text | nach Merge, durch `drift-revert-apply.yml` |
| `accept` | Realität | PR ändert die `.tf`-Dateien auf die echten Werte | keins |
| `report` | - | nur Report/Issue | keins |

Zusätzlich im `revert`-Modus: **Auto-Apply** ohne PR, nur wenn

1. `auto_apply.enabled: true` für den Stack gesetzt ist (Opt-in, Default aus),
2. jede Ressource und `max_severity` des Reports `low` sind (fest, nicht konfigurierbar),
3. jeder Drift ein reines `update` ist (kein delete/create/replace),
4. der gezielte Plan vor dem Apply nur `update` auf genau diesen Adressen enthält.

Fehlt der Schweregrad einer Ressource, gilt sie als `high`.

## Ablauf revert

```
drift-detect.yml ─► drift-remediate.yml ─► decide
                                            ├─ auto_apply ─► plan -target ─► verify ─► apply
                                            └─ revert_pr  ─► plan -target ─► PR (Marker + Plan)
PR-Merge auf main ─► drift-revert-apply.yml ─► plan -target ─► verify ─► apply (saved plan)
```

`verify` bricht ab, wenn

- der Plan Adressen außerhalb der geprüften Targets ändert,
- sich Actions gegenüber dem Plan im PR geändert haben (z.B. update wurde zu replace),
- der Marker älter als `max_marker_age_hours` (Default 72) ist.

Für eine zweite Freigabe vor dem Apply: im GitHub-Environment `drift-remediation`
Required Reviewers eintragen.

## Ablauf accept

Der Editor ändert nur, was er sicher ändern kann:

- Attribute auf oberster Ebene des Resource-Blocks, die im Code bereits als Literal stehen
  (String, Zahl, Bool, Liste von Skalaren, Map wie `tags`).
- Danach `terraform fmt`.

Als **manuell** im PR-Text markiert (Checkliste):

- Werte, die im Code aus Ausdrücken kommen (`var.`, `local.`, Interpolation, Funktionen),
- Attribute, die im Code fehlen (oft computed),
- verschachtelte Blöcke (z.B. `ingress` einer Security Group, NSG-Regeln),
- Ressourcen in Modulen oder mit `count`/`for_each`,
- außerhalb gelöschte Ressourcen (Vorschlag: `removed`-Block oder Revert).

`tags_all`, `id`, `arn`, `etag`, `last_modified` werden ignoriert.

## Konfiguration

`.drift-guard.json` im Repo-Root, Beispiel in `.drift-guard.example.json`.

## Einbindung

```yaml
jobs:
  detect:
    uses: ./.github/workflows/drift-detect.yml
    with: { stack: prod-aws, workdir: infra/aws }
  remediate:
    needs: detect
    if: needs.detect.outputs.drift-detected == 'true'
    uses: ./.github/workflows/drift-remediate.yml
    with:
      stack: prod-aws
      workdir: infra/aws
      artifact-name: ${{ needs.detect.outputs.artifact-name }}
      cloud: aws
      aws-role-arn: arn:aws:iam::123456789012:role/drift-guard
```

Apply nach Merge, eine Datei pro Stack:

```yaml
on:
  push:
    branches: [main]
    paths: [".drift-guard/revert/prod-aws.json"]
jobs:
  apply:
    uses: ./.github/workflows/drift-revert-apply.yml
    with: { stack: prod-aws, workdir: infra/aws, cloud: aws, aws-role-arn: "..." }
```

Azure: `cloud: azure` plus `azure-client-id`, `azure-tenant-id`, `azure-subscription-id`
(OIDC über `ARM_USE_OIDC`).

Rechte: `contents: write`, `pull-requests: write`, `id-token: write`. In den Repo-Settings
muss "Allow GitHub Actions to create and approve pull requests" aktiv sein.

## CLI

```
python -m drift_guard.remediation decide    --plan plan.json --report drift-report.json --stack S
python -m drift_guard.remediation remediate --plan plan.json --report drift-report.json --stack S --workdir infra
python -m drift_guard.remediation verify    --plan apply.json (--marker M | --decision decision.json)
python -m drift_guard.remediation targets   (--marker M | --decision decision.json)
```

## Tests ohne Cloud

`python -m unittest discover -s tests -t .` nutzt synthetische `terraform show -json`-Fixtures
für AWS und Azure unter `tests/remediation/fixtures/`. Kein Cloud-Zugang, kein Terraform nötig.

## Annahmen (v1)

- **A1** Input ist der Refresh-only-Plan (`resource_drift`). Geänderte Attribute = Diff
  zwischen letztem State und Realität. Weicht der Code schon vom State ab (unapplied
  Änderungen), sieht accept das nicht.
- **A2** Revert nutzt `-target` auf die gedrifteten Adressen, damit keine fremden,
  noch nicht applizierten Code-Änderungen mitlaufen. `verify` lässt keine Änderung
  außerhalb der Targets zu.
- **A3** Auto-Apply gibt es nur im Modus revert. Im Modus accept würde ein Apply die
  akzeptierte Änderung rückgängig machen.
- **A4** Außerhalb von Terraform neu angelegte Ressourcen sieht der Plan nicht. Sie
  sind nicht Teil von v1.
- **A5** Artefakt aus `drift-detect.yml`: `drift-<stack>` mit `plan.json` und
  `drift-report.json`. Den Namen am besten über `needs.detect.outputs.artifact-name`
  durchreichen. Fehlt `drift-report.json`, gilt jeder Drift als `high` (nie Auto-Apply).
- **A6** PRs erstellt `peter-evans/create-pull-request@v7`, ein Branch pro Stack und
  Modus (`drift-guard/<mode>/<stack>`); neue Läufe aktualisieren den offenen PR.
- **A7** Accept-Edits nur im Root-Modul (`<workdir>/*.tf`).
