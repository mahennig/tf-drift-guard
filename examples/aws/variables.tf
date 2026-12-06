variable "region" {
  description = "AWS-Region des Beispiel-Stacks."
  type        = string
  default     = "eu-central-1"
}

variable "name_prefix" {
  description = "Präfix für Ressourcennamen."
  type        = string
  default     = "drift-guard-demo"
}

variable "app_config_value" {
  description = "Wert des SSM-Parameters. Eine Änderung außerhalb von Terraform ist Drift."
  type        = string
  default     = "feature-x=off"
}
