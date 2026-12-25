variable "name" {
  type = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,54}$", var.name))
    error_message = "O nome do cluster deve ter de 3 a 55 caracteres minúsculos, números ou hífens."
  }
}

variable "subnet_ids" {
  type = list(string)
  validation {
    condition     = length(var.subnet_ids) >= 2
    error_message = "O cluster exige subnets privadas em pelo menos duas zonas."
  }
}

variable "kubernetes_version" {
  type = string
  validation {
    condition     = can(regex("^1\\.[0-9]{2}$", var.kubernetes_version))
    error_message = "Informe explicitamente uma versão Kubernetes suportada pelo EKS, no formato 1.xx."
  }
}

variable "admin_principal_arns" {
  type = set(string)
  validation {
    condition     = length(var.admin_principal_arns) > 0 && alltrue([for arn in var.admin_principal_arns : can(regex("^arn:aws:iam::[0-9]{12}:(role|user)/.+$", arn))])
    error_message = "Informe pelo menos um ARN de role ou usuário IAM administrativo autorizada."
  }
}

variable "public_access_cidrs" {
  type    = set(string)
  default = []
  validation {
    condition     = alltrue([for cidr in var.public_access_cidrs : can(cidrnetmask(cidr)) && try(tonumber(split("/", cidr)[1]) >= 8, false)])
    error_message = "O endpoint público aceita somente CIDRs IPv4 explícitos com prefixo de pelo menos /8."
  }
}

variable "node_pools" {
  type = map(object({
    instance_types = list(string)
    min_size       = number
    max_size       = number
    desired_size   = number
    disk_size      = number
    capacity_type  = optional(string, "ON_DEMAND")
    labels         = optional(map(string), {})
    taints = optional(map(object({
      key    = string
      value  = string
      effect = string
    })), {})
  }))
  validation {
    condition = length(var.node_pools) > 0 && alltrue([
      for name, pool in var.node_pools :
      can(regex("^[a-z][a-z0-9-]{0,29}$", name)) &&
      length(pool.instance_types) > 0 &&
      alltrue([for instance_type in pool.instance_types : trimspace(instance_type) != ""]) &&
      pool.min_size >= 0 && floor(pool.min_size) == pool.min_size &&
      pool.max_size >= 1 && floor(pool.max_size) == pool.max_size &&
      pool.desired_size >= pool.min_size && pool.desired_size <= pool.max_size &&
      floor(pool.desired_size) == pool.desired_size &&
      pool.disk_size >= 20 && floor(pool.disk_size) == pool.disk_size &&
      contains(["ON_DEMAND", "SPOT"], pool.capacity_type) &&
      alltrue([for taint in values(pool.taints) : contains(["NO_SCHEDULE", "NO_EXECUTE", "PREFER_NO_SCHEDULE"], taint.effect)])
    ])
    error_message = "Os grupos de nós exigem nomes válidos, tipos de instância, escala inteira coerente, discos de pelo menos 20 GiB e taints válidos."
  }
  validation {
    condition     = sum([for pool in values(var.node_pools) : pool.min_size]) >= 1
    error_message = "O conjunto de grupos deve manter pelo menos um nó mínimo."
  }
}

variable "tags" {
  type    = map(string)
  default = {}
}


variable "addon_versions" {
  type    = map(string)
  default = {}
}
