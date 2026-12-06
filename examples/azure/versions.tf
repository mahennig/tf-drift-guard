terraform {
  required_version = ">= 1.6.0"

  required_providers {
    azurerm = {
      source = "hashicorp/azurerm"
      # Annahme: 4.x bewusst gewählt, 5.x noch nicht gegen dieses Beispiel getestet.
      version = "~> 4.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

# Authentifizierung kommt komplett aus der Umgebung (ARM_USE_OIDC,
# ARM_CLIENT_ID, ARM_TENANT_ID, ARM_SUBSCRIPTION_ID). Der Workflow setzt sie.
provider "azurerm" {
  features {}
}
