variable "name" {
  type = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,63}$", var.name))
    error_message = "O nome da role deve ter de 3 a 64 caracteres minúsculos, números ou hífens."
  }
}

variable "aws_region" {
  type = string
  validation {
    condition     = can(regex("^[a-z]{2}(-[a-z]+)+-[0-9]+$", var.aws_region))
    error_message = "Informe uma região AWS válida."
  }
}

variable "aws_account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "A conta AWS deve ter 12 dígitos."
  }
}

variable "cluster_name" {
  type = string
  validation {
    condition     = can(regex("^[a-zA-Z0-9][a-zA-Z0-9_-]{0,99}$", var.cluster_name))
    error_message = "Informe o nome do cluster EKS de destino."
  }
}

variable "namespace" {
  type = string
  validation {
    condition     = can(regex("^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$", var.namespace))
    error_message = "Informe um namespace Kubernetes válido."
  }
}

variable "service_account" {
  type = string
  validation {
    condition     = length(var.service_account) <= 253 && alltrue([for label in split(".", var.service_account) : can(regex("^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$", label))])
    error_message = "Informe uma ServiceAccount Kubernetes válida."
  }
}

variable "s3_permissions" {
  type = map(object({
    read     = optional(bool, false)
    write    = optional(bool, false)
    prefixes = optional(set(string), [""])
  }))
  default = {}
  validation {
    condition = alltrue([
      for bucket, permission in var.s3_permissions :
      can(regex("^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", bucket)) &&
      (permission.read || permission.write) && length(permission.prefixes) > 0 &&
      alltrue([for prefix in permission.prefixes : !startswith(prefix, "/") && !can(regex("[\\x00-\\x1f\\x7f*?]", prefix)) && !contains(split("/", prefix), "..") && !strcontains(prefix, "$${")])
    ])
    error_message = "Cada bucket exige nome válido, leitura ou escrita explícita e prefixos relativos sem controles, curingas ou segmentos de travessia."
  }
}

variable "secret_arns" {
  type    = set(string)
  default = []
  validation {
    condition     = alltrue([for arn in var.secret_arns : can(regex("^arn:aws:secretsmanager:${var.aws_region}:${var.aws_account_id}:secret:[a-zA-Z0-9/_+=.@-]+$", arn))])
    error_message = "Informe ARNs exatos de Secrets Manager da conta e região do workload, sem curingas."
  }
  validation {
    condition     = length(var.secret_arns) > 0 || length(var.s3_permissions) > 0
    error_message = "A identidade exige ao menos uma permissão explícita de S3 ou Secret."
  }
}

variable "permissions_boundary_arn" {
  type    = string
  default = null
  validation {
    condition     = var.permissions_boundary_arn == null || startswith(var.permissions_boundary_arn, "arn:aws:iam::${var.aws_account_id}:policy/")
    error_message = "A permissions boundary deve pertencer à conta do workload."
  }
}

variable "tags" {
  type    = map(string)
  default = {}
}

variable "s3_kms_keys" {
  type    = map(string)
  default = {}
  validation {
    condition = alltrue([
      for bucket, arn in var.s3_kms_keys : contains(keys(var.s3_permissions), bucket) && can(regex("^arn:aws:kms:${var.aws_region}:${var.aws_account_id}:key/[a-zA-Z0-9-]+$", arn))
    ])
    error_message = "Chaves KMS exigem bucket autorizado e ARN exato da mesma conta e região."
  }
}
