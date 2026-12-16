variable "name" {
  type        = string
  description = "Prefixo dos recursos compartilhados de dados."

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{0,38}[a-z0-9]$", var.name))
    error_message = "O prefixo deve ter entre 2 e 40 caracteres minúsculos, números ou hífens."
  }
}

variable "vpc_id" {
  type        = string
  description = "VPC privada dos serviços de dados."
}

variable "subnet_ids" {
  type        = list(string)
  description = "Subnets privadas em zonas distintas."

  validation {
    condition     = length(distinct(var.subnet_ids)) >= 2
    error_message = "Os serviços de dados exigem pelo menos duas subnets privadas distintas."
  }
}

variable "client_security_group_ids" {
  type        = map(string)
  description = "Security groups dos nós autorizados, indexados por identificadores estáveis de cluster."

  validation {
    condition     = length(var.client_security_group_ids) > 0
    error_message = "Informe ao menos um security group de cliente."
  }
}

variable "rds_engine_version" {
  type        = string
  description = "Versão PostgreSQL verificada na região antes do provisionamento."

  validation {
    condition     = can(regex("^[0-9]+\\.[0-9]+$", var.rds_engine_version))
    error_message = "Informe a versão PostgreSQL no formato major.minor disponível na região."
  }
}

variable "rds_instance_class" {
  type        = string
  description = "Classe da instância PostgreSQL de homologação."
  default     = "db.t4g.micro"
}

variable "rds_allocated_storage" {
  type        = number
  description = "Armazenamento PostgreSQL inicial em GiB."
  default     = 20

  validation {
    condition     = var.rds_allocated_storage >= 20 && floor(var.rds_allocated_storage) == var.rds_allocated_storage
    error_message = "O armazenamento PostgreSQL deve ser um inteiro de pelo menos 20 GiB."
  }
}

variable "rds_max_allocated_storage" {
  type        = number
  description = "Teto do crescimento automático do armazenamento PostgreSQL em GiB."
  default     = 100

  validation {
    condition     = var.rds_max_allocated_storage >= var.rds_allocated_storage && floor(var.rds_max_allocated_storage) == var.rds_max_allocated_storage
    error_message = "O teto de armazenamento deve ser inteiro e maior ou igual ao tamanho inicial."
  }
}

variable "rds_multi_az" {
  type        = bool
  description = "Habilitar standby Multi-AZ no PostgreSQL."
  default     = false
}

variable "rds_final_snapshot_identifier" {
  type        = string
  description = "Nome inédito do snapshot final ao remover o banco; null usa o prefixo seguido de final."
  default     = null
  nullable    = true

  validation {
    condition     = var.rds_final_snapshot_identifier == null || can(regex("^[a-zA-Z][a-zA-Z0-9-]{0,253}[a-zA-Z0-9]$", var.rds_final_snapshot_identifier))
    error_message = "O identificador do snapshot deve começar por letra e terminar em letra ou número."
  }
}

variable "mq_engine_version" {
  type        = string
  description = "Versão RabbitMQ major.minor disponível no Amazon MQ da região."

  validation {
    condition     = can(regex("^[0-9]+\\.[0-9]+$", var.mq_engine_version))
    error_message = "Informe a versão RabbitMQ major.minor disponível no Amazon MQ da região."
  }
}

variable "mq_instance_type" {
  type        = string
  description = "Classe do broker RabbitMQ."
  default     = "mq.t3.micro"
}

variable "mq_deployment_mode" {
  type        = string
  description = "Topologia do broker de homologação."
  default     = "SINGLE_INSTANCE"

  validation {
    condition     = contains(["SINGLE_INSTANCE", "CLUSTER_MULTI_AZ"], var.mq_deployment_mode)
    error_message = "O modo RabbitMQ deve ser SINGLE_INSTANCE ou CLUSTER_MULTI_AZ."
  }

  validation {
    condition     = var.mq_deployment_mode != "CLUSTER_MULTI_AZ" || length(distinct(var.subnet_ids)) >= 3
    error_message = "Um cluster RabbitMQ exige três subnets privadas em zonas distintas."
  }

  validation {
    condition     = var.mq_deployment_mode != "CLUSTER_MULTI_AZ" || var.mq_instance_type != "mq.t3.micro"
    error_message = "A classe mq.t3.micro não suporta CLUSTER_MULTI_AZ."
  }
}

variable "mq_username" {
  type        = string
  description = "Usuário inicial do broker, fornecido pelo operador."

  validation {
    condition     = can(regex("^[a-zA-Z0-9._~-]{1,100}$", var.mq_username))
    error_message = "O usuário do broker deve ter de 1 a 100 caracteres alfanuméricos ou . _ ~ -."
  }
}

variable "mq_password" {
  type        = string
  description = "Senha inicial RabbitMQ por entrada sensível; o provider a mantém no estado Terraform."
  sensitive   = true

  validation {
    condition     = length(var.mq_password) >= 12 && length(var.mq_password) <= 250 && length(distinct(split("", var.mq_password))) >= 4 && can(regex("^[\\x20-\\x7E]+$", var.mq_password)) && !can(regex("[,:=]", var.mq_password))
    error_message = "A senha exige de 12 a 250 caracteres ASCII imprimíveis, quatro caracteres distintos e ausência de vírgula, dois-pontos e igual."
  }
}

variable "s3_bucket_names" {
  type        = map(string)
  description = "Nomes globais dos buckets originals e archives."

  validation {
    condition     = toset(keys(var.s3_bucket_names)) == toset(["originals", "archives"]) && length(distinct(values(var.s3_bucket_names))) == 2
    error_message = "Informe os buckets originals e archives com nomes distintos."
  }

  validation {
    condition     = alltrue([for name in values(var.s3_bucket_names) : can(regex("^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$", name))])
    error_message = "Os nomes dos buckets devem ter de 3 a 63 caracteres minúsculos, números ou hífens."
  }
}

variable "ecr_repositories" {
  type        = set(string)
  description = "Nomes dos repositórios de imagem fornecidos pela configuração de provisionamento."
  default     = []

  validation {
    condition     = alltrue([for name in var.ecr_repositories : length(name) >= 2 && length(name) <= 256 && can(regex("^[a-z0-9]+(?:[._/-][a-z0-9]+)*$", name))])
    error_message = "Os nomes ECR devem seguir o formato aceito pelo serviço, com 2 a 256 caracteres."
  }
}

variable "tags" {
  type        = map(string)
  description = "Tags comuns do ambiente."
  default     = {}
}
