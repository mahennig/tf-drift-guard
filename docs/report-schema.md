# Report-Schema (`drift-report.json`)

Erzeugt von `python -m drift_guard classify` bzw. der Action
`.github/actions/classify`. Version 1.

```json
{
  "schema_version": 1,
  "stack": "azure/prod",
  "drift": true,
  "max_severity": "high",
  "findings": [
    {
      "address": "azurerm_network_security_rule.ssh",
      "provider": "azurerm",
      "type": "azurerm_network_security_rule",
      "actions": ["update"],
      "severity": "high",
      "changed_attributes": ["source_address_prefix"],
      "reasons": ["Sicherheitsrelevanter Ressourcentyp azurerm_network_security_rule"]
    }
  ]
}
```

| Feld | Typ | Bedeutung |
|---|---|---|
| `schema_version` | int | Erhöht sich bei inkompatiblen Änderungen. |
| `stack` | string | Name aus `--stack` bzw. `stack-name`. |
| `drift` | bool | `true`, wenn mindestens ein Finding existiert. |
| `max_severity` | `none` \| `low` \| `medium` \| `high` | Höchste Stufe aller Findings. `none` = kein Drift. |
| `findings[]` | array | Sortiert nach Schweregrad (high zuerst), dann Adresse. Eine Adresse kommt höchstens einmal vor. |
| `.address` | string | Terraform-Adresse, z. B. `module.net.aws_security_group.web`. |
| `.provider` | string | Kurzname aus `provider_name`, z. B. `aws`, `azurerm`. |
| `.type` | string | Ressourcentyp. |
| `.actions` | string[] | Terraform-Aktionen: `create`, `update`, `delete`; Replace = `["delete","create"]` oder `["create","delete"]`. |
| `.severity` | `low` \| `medium` \| `high` | Einstufung, siehe [severity.md](severity.md). |
| `.changed_attributes` | string[] | Geänderte Top-Level-Attribute, sortiert. |
| `.reasons` | string[] | Begründungen in Klartext (Deutsch). Nicht maschinell auswerten. |

Für Self-Healing gilt: automatisch anwenden nur bei `max_severity == "low"`.
