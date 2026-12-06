resource "azurerm_resource_group" "main" {
  name     = "rg-app-prod"
  location = "westeurope"
}

resource "azurerm_storage_account" "main" {
  name                     = "stappprod"
  resource_group_name      = azurerm_resource_group.main.name
  location                 = azurerm_resource_group.main.location
  account_tier             = "Standard"
  account_replication_type = "LRS"
  min_tls_version          = "TLS1_2"

  tags = {
    env = "prod"
  }
}

resource "azurerm_storage_account" "logs" {
  for_each                 = toset(["a", "b"])
  name                     = "stlogs${each.key}"
  resource_group_name      = azurerm_resource_group.main.name
  location                 = "westeurope"
  account_tier             = "Standard"
  account_replication_type = "LRS"
}
