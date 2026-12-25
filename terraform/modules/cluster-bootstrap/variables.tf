variable "name" {
  type = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,54}$", var.name))
    error_message = "O nome do bootstrap deve ter de 3 a 55 caracteres minúsculos, números ou hífens."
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

variable "vpc_id" {
  type = string
}

variable "vpc_cidr" {
  type = string
  validation {
    condition     = can(cidrnetmask(var.vpc_cidr))
    error_message = "O bootstrap exige um CIDR IPv4 válido."
  }
}

variable "subnet_ids" {
  type = list(string)
  validation {
    condition     = length(var.subnet_ids) > 0 && length(distinct(var.subnet_ids)) == length(var.subnet_ids)
    error_message = "Informe subnets privadas distintas para o executor."
  }
}

variable "clusters" {
  type = map(object({
    name                       = string
    endpoint                   = string
    certificate_authority_data = string
    node_security_group_id     = string
  }))
  validation {
    condition     = length(var.clusters) > 0 && alltrue([for cluster in values(var.clusters) : startswith(cluster.endpoint, "https://") && trimspace(cluster.name) != ""])
    error_message = "Informe ao menos um cluster com nome e endpoint HTTPS."
  }
}

variable "artifact_bucket_name" {
  type = string
  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", var.artifact_bucket_name))
    error_message = "Informe o bucket privado dos artefatos de bootstrap."
  }
}

variable "artifact_kms_key_arn" {
  type = string
  validation {
    condition     = can(regex("^arn:[a-z-]+:kms:[a-z0-9-]+:[0-9]{12}:key/.+$", var.artifact_kms_key_arn))
    error_message = "Informe o ARN da chave KMS dos artefatos."
  }
}

variable "permissions_boundary_arn" {
  type    = string
  default = null
  validation {
    condition     = var.permissions_boundary_arn == null || can(regex("^arn:[a-z-]+:iam::[0-9]{12}:policy/.+$", var.permissions_boundary_arn))
    error_message = "A permissions boundary deve ser um ARN de política IAM."
  }
}

variable "tags" {
  type    = map(string)
  default = {}
}
