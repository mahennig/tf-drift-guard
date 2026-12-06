variable "location" {
  description = "Azure-Region des Beispiel-Stacks."
  type        = string
  default     = "westeurope"
}

variable "name_prefix" {
  description = "Präfix für Ressourcennamen (nur Kleinbuchstaben und Ziffern, max. 11 Zeichen)."
  type        = string
  default     = "driftguard"

  validation {
    condition     = can(regex("^[a-z0-9]{3,11}$", var.name_prefix))
    error_message = "name_prefix: 3-11 Zeichen, nur a-z und 0-9."
  }
}
