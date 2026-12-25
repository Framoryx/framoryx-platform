variable "aws_region" {
  type        = string
  description = "Região AWS de homologação."
  validation {
    condition     = can(regex("^[a-z]{2}(-[a-z]+)+-[0-9]+$", var.aws_region))
    error_message = "Informe uma região AWS válida."
  }
}

variable "aws_account_id" {
  type        = string
  description = "Conta autorizada para o provisionamento."
  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "A conta AWS deve ter 12 dígitos."
  }
}

variable "name_prefix" {
  type        = string
  default     = "framoryx-hml"
  description = "Prefixo dos recursos de homologação."
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,19}$", var.name_prefix))
    error_message = "Use prefixo de 2 a 20 caracteres minúsculos, números e hífens."
  }
}

variable "vpc_cidr" {
  type        = string
  default     = "10.40.0.0/16"
  description = "CIDR IPv4 da VPC; conferir ausência de sobreposição com redes conectadas."
}

variable "availability_zones" {
  type        = list(string)
  description = "Zonas de disponibilidade existentes na região escolhida."
  validation {
    condition     = length(var.availability_zones) >= 2 && length(distinct(var.availability_zones)) == length(var.availability_zones)
    error_message = "Informe pelo menos duas zonas distintas."
  }
}

variable "nat_mode" {
  type        = string
  default     = "single"
  description = "single reduz custo; per_az mantém saída independente por zona."
}

variable "kubernetes_version" {
  type        = string
  description = "Versão EKS explicitamente validada na região e no período de suporte."
}

variable "admin_principal_arns" {
  type        = set(string)
  description = "ARNs IAM estáveis de usuários ou roles responsáveis pelo acesso ao cluster."
  validation {
    condition     = length(var.admin_principal_arns) > 0 && alltrue([for arn in var.admin_principal_arns : can(regex("^arn:aws:iam::[0-9]{12}:(role|user)/.+$", arn))])
    error_message = "Informe pelo menos um ARN IAM de usuário ou role, sem usar sessão STS."
  }
}

variable "clusters" {
  type = map(object({
    public_access_cidrs = optional(set(string), [])
    node_pools = map(object({
      instance_types = list(string)
      min_size       = number
      max_size       = number
      desired_size   = number
      disk_size      = number
      labels         = optional(map(string), {})
      taints = optional(map(object({
        key    = string
        value  = string
        effect = string
      })), {})
      capacity_type = optional(string, "ON_DEMAND")
    }))
  }))
  default = {
    hml-1 = {
      node_pools = {
        system = {
          instance_types = ["t3.medium"]
          min_size       = 1
          max_size       = 2
          desired_size   = 1
          disk_size      = 30
        }
        extraction = {
          instance_types = ["t3.large"]
          min_size       = 0
          max_size       = 2
          desired_size   = 0
          disk_size      = 50
          labels         = { "framoryx.io/workload" = "extraction" }
          taints = {
            extraction = {
              key    = "framoryx.io/workload"
              value  = "extraction"
              effect = "NO_SCHEDULE"
            }
          }
        }
      }
    }
  }
  description = "Clusters identificados por nomes estáveis, com capacidade parametrizada por grupo."
  validation {
    condition     = length(var.clusters) >= 1 && alltrue([for name, cluster in var.clusters : can(regex("^[a-z][a-z0-9-]{0,19}$", name)) && length(cluster.node_pools) >= 1])
    error_message = "Mantenha pelo menos um cluster com grupos de nós e nomes válidos."
  }
}

variable "rds_engine_version" {
  type        = string
  description = "Versão PostgreSQL disponível e validada na região escolhida."
}

variable "rds_instance_class" {
  type        = string
  default     = "db.t4g.micro"
  description = "Classe inicial proposta para medições em HML."
}

variable "rds_multi_az" {
  type        = bool
  default     = false
  description = "Habilitar standby Multi-AZ após avaliação de custo."
}

variable "mq_engine_version" {
  type        = string
  description = "Versão RabbitMQ suportada por Amazon MQ na região escolhida."
}

variable "mq_instance_type" {
  type        = string
  default     = "mq.t3.micro"
  description = "Classe inicial compatível com o modo de implantação escolhido."
}

variable "mq_deployment_mode" {
  type        = string
  default     = "SINGLE_INSTANCE"
  description = "SINGLE_INSTANCE para a base HML; CLUSTER_MULTI_AZ exige três zonas e classe compatível."
}

variable "mq_username" {
  type        = string
  default     = "framoryx"
  description = "Usuário inicial do broker."
}

variable "mq_password" {
  type        = string
  sensitive   = true
  description = "Senha fornecida fora do Git; o provider a registra no estado protegido."
}

variable "artifact_bucket_names" {
  type = object({
    originals = string
    archives  = string
  })
  description = "Nomes globais dos buckets privados de originais e ZIPs."
  validation {
    condition     = var.artifact_bucket_names.originals != var.artifact_bucket_names.archives
    error_message = "Use buckets distintos para originais e resultados."
  }
}

variable "ecr_repositories" {
  type        = set(string)
  default     = []
  description = "Repositórios de imagens solicitados pelo operador, sem catálogo de serviços no código."
}

variable "rds_final_snapshot_identifier" {
  type        = string
  default     = null
  description = "Identificador único do snapshot final se a instância for removida após revisão."
}


variable "eks_addon_versions" {
  type        = map(string)
  default     = {}
  description = "Versões dos addons resolvidas e verificadas pelo preflight regional."
}

variable "delivery_artifact_bucket" {
  type        = string
  default     = null
  description = "Bucket de entrega da foundation, separado do estado e dos objetos de mídia."
}

variable "delivery_artifact_key_arn" {
  type        = string
  default     = null
  description = "Chave KMS dos artefatos de entrega."
}

variable "workload_identities" {
  type = map(object({
    cluster         = string
    namespace       = string
    service_account = string
    s3_permissions = optional(map(object({
      read     = optional(bool, false)
      write    = optional(bool, false)
      prefixes = optional(set(string), [""])
    })), {})
    secret_arns = optional(set(string), [])
  }))
  default     = {}
  description = "Identidades por namespace e ServiceAccount, fornecidas pela organização sem catálogo fixo de aplicações."
}
