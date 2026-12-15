mock_provider "aws" {
  override_during = plan
}

variables {
  name               = "framoryx-test"
  vpc_cidr           = "10.40.0.0/16"
  availability_zones = ["us-east-1a", "us-east-1b"]
}

run "private_subnets_have_nat_and_s3_access" {
  command = plan

  module {
    source = "../../modules/network"
  }

  assert {
    condition     = aws_vpc.this.enable_dns_support && aws_vpc.this.enable_dns_hostnames
    error_message = "A rede precisa de resolução DNS para os serviços gerenciados."
  }

  assert {
    condition     = length(aws_subnet.private) == 2 && length(aws_subnet.public) == 2
    error_message = "Cada zona deve receber uma subnet pública e uma privada."
  }

  assert {
    condition     = alltrue([for subnet in aws_subnet.public : !subnet.map_public_ip_on_launch])
    error_message = "As subnets não devem atribuir IPs públicos automaticamente aos workloads."
  }

  assert {
    condition     = length(aws_nat_gateway.this) == 1
    error_message = "A configuração inicial deve usar um NAT compartilhado explícito."
  }

  assert {
    condition     = aws_vpc_endpoint.s3.vpc_endpoint_type == "Gateway"
    error_message = "O acesso a objetos precisa do endpoint S3 previsto para a rede privada."
  }
}

run "nat_per_zone_is_configurable" {
  command = plan

  module {
    source = "../../modules/network"
  }

  variables {
    nat_mode = "per_az"
  }

  assert {
    condition     = length(aws_nat_gateway.this) == 2
    error_message = "O modo por zona deve criar um NAT para cada zona configurada."
  }
}

run "reject_duplicate_zones" {
  command = plan

  module {
    source = "../../modules/network"
  }

  variables {
    availability_zones = ["us-east-1a", "us-east-1a"]
  }

  expect_failures = [var.availability_zones]
}

run "reject_insufficient_subnet_space" {
  command = plan

  module {
    source = "../../modules/network"
  }

  variables {
    subnet_newbits = 1
  }

  expect_failures = [var.subnet_newbits]
}
