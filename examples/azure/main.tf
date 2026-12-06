# Bewusst kleiner Stack mit typischen Drift-Kandidaten:
#  - Tags an der Resource Group (meist harmlos)
#  - Netzwerkzugriff und TLS am Storage Account (sicherheitsrelevant)
#  - NSG-Regel (sicherheitsrelevant, wird gern "kurz mal" im Portal geöffnet)

resource "azurerm_resource_group" "this" {
  name     = "rg-${var.name_prefix}-demo"
  location = var.location

  tags = {
    owner      = "platform-team"
    managed-by = "terraform"
  }
}

resource "random_string" "suffix" {
  length  = 6
  upper   = false
  special = false
}

resource "azurerm_storage_account" "data" {
  name                     = "st${var.name_prefix}${random_string.suffix.result}"
  resource_group_name      = azurerm_resource_group.this.name
  location                 = azurerm_resource_group.this.location
  account_tier             = "Standard"
  account_replication_type = "LRS"

  min_tls_version                 = "TLS1_2"
  https_traffic_only_enabled      = true
  allow_nested_items_to_be_public = false
  public_network_access_enabled   = false

  tags = azurerm_resource_group.this.tags
}

resource "azurerm_network_security_group" "app" {
  name                = "nsg-${var.name_prefix}-app"
  location            = azurerm_resource_group.this.location
  resource_group_name = azurerm_resource_group.this.name

  security_rule {
    name                       = "allow-https-inbound"
    priority                   = 100
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_range     = "443"
    source_address_prefix      = "AzureFrontDoor.Backend"
    destination_address_prefix = "*"
  }

  tags = azurerm_resource_group.this.tags
}
