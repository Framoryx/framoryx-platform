variable "name" {
  type = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,31}$", var.name))
    error_message = "O nome deve ter de 3 a 32 caracteres minúsculos, números ou hífens."
  }
}

variable "vpc_cidr" {
  type = string
  validation {
    condition     = can(cidrnetmask(var.vpc_cidr))
    error_message = "Informe um CIDR IPv4 válido para a VPC."
  }
}

variable "availability_zones" {
  type = list(string)
  validation {
    condition     = length(var.availability_zones) >= 2 && length(distinct(var.availability_zones)) == length(var.availability_zones)
    error_message = "Informe pelo menos duas zonas de disponibilidade distintas."
  }
}

variable "subnet_newbits" {
  type    = number
  default = 4
  validation {
    condition     = var.subnet_newbits >= 1 && floor(var.subnet_newbits) == var.subnet_newbits && 2 * length(var.availability_zones) <= pow(2, var.subnet_newbits) && can(cidrsubnet(var.vpc_cidr, var.subnet_newbits, 0))
    error_message = "A divisão do CIDR deve comportar uma subnet pública e uma privada por zona."
  }
}

variable "nat_mode" {
  type    = string
  default = "single"
  validation {
    condition     = contains(["single", "per_az"], var.nat_mode)
    error_message = "Use single ou per_az para os gateways NAT."
  }
}

variable "tags" {
  type    = map(string)
  default = {}
}
