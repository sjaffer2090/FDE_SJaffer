variable "region" {
  type    = string
  default = "us-west-2"
}

variable "name" {
  type    = string
  default = "coldchain-agent"
}

variable "cluster_name" {
  description = "Existing EKS cluster with the Pod Identity agent add-on."
  type        = string
}

variable "namespace" {
  type    = string
  default = "coldchain"
}

variable "bedrock_model_arns" {
  description = "Models the agent may call. Empty means none, and the offline planner runs."
  type        = list(string)
  default     = []
  validation {
    condition     = !anytrue([for arn in var.bedrock_model_arns : strcontains(arn, "*")])
    error_message = "Name each model. Wildcards would allow every model, at any price."
  }
}

variable "audit_retention_days" {
  type    = number
  default = 30
}

variable "audit_lock_mode" {
  type    = string
  default = "GOVERNANCE"
  validation {
    condition     = contains(["GOVERNANCE", "COMPLIANCE"], var.audit_lock_mode)
    error_message = "Use GOVERNANCE or COMPLIANCE."
  }
}
