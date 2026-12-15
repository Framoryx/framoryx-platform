mock_provider "aws" {
  override_during = plan

  mock_resource "aws_kms_key" {
    defaults = {
      arn = "arn:aws:kms:us-east-1:123456789012:key/12345678-1234-1234-1234-123456789012"
    }
  }

  mock_data "aws_partition" {
    defaults = {
      partition = "aws"
    }
  }

  mock_resource "aws_iam_role" {
    defaults = {
      arn = "arn:aws:iam::123456789012:role/mock"
    }
  }

  mock_resource "aws_eks_cluster" {
    defaults = {
      certificate_authority = [{ data = "bW9jay1jYQ==" }]
      vpc_config = {
        cluster_security_group_id = "sg-0123456789abcdef0"
      }
    }
  }
}

variables {
  name                 = "framoryx-test"
  subnet_ids           = ["subnet-0123456789abcdef0", "subnet-0123456789abcdef1"]
  kubernetes_version   = "1.35"
  admin_principal_arns = ["arn:aws:iam::123456789012:role/hml-admin"]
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
      labels = {
        "framoryx.io/workload" = "extraction"
      }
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

run "private_api_and_node_groups_are_protected" {
  command = plan

  module {
    source = "../../modules/eks"
  }

  assert {
    condition     = aws_eks_cluster.this.vpc_config[0].endpoint_private_access && !aws_eks_cluster.this.vpc_config[0].endpoint_public_access
    error_message = "A API do cluster deve ser privada na configuração inicial."
  }

  assert {
    condition     = !aws_eks_cluster.this.access_config[0].bootstrap_cluster_creator_admin_permissions && aws_eks_cluster.this.access_config[0].authentication_mode == "API"
    error_message = "O acesso administrativo deve vir das entradas explícitas configuradas."
  }

  assert {
    condition     = aws_launch_template.nodes["system"].block_device_mappings[0].ebs[0].encrypted && aws_launch_template.nodes["extraction"].metadata_options[0].http_tokens == "required"
    error_message = "Os nós devem usar disco criptografado e metadados IMDSv2."
  }

  assert {
    condition     = aws_eks_node_group.this["extraction"].scaling_config[0].desired_size == 0 && aws_eks_node_group.this["system"].scaling_config[0].min_size == 1
    error_message = "A capacidade de extração deve ser independente do mínimo de nós do sistema."
  }

  assert {
    condition     = one(aws_eks_node_group.this["extraction"].taint).effect == "NO_SCHEDULE"
    error_message = "O grupo dedicado deve preservar o isolamento por taint solicitado."
  }
}

run "reject_world_access_to_cluster_api" {
  command = plan

  module {
    source = "../../modules/eks"
  }

  variables {
    public_access_cidrs = ["0.0.0.0/0"]
  }

  expect_failures = [var.public_access_cidrs]
}

run "reject_inconsistent_node_capacity" {
  command = plan

  module {
    source = "../../modules/eks"
  }

  variables {
    node_pools = {
      system = {
        instance_types = ["t3.medium"]
        min_size       = 1
        max_size       = 2
        desired_size   = 3
        disk_size      = 30
      }
    }
  }

  expect_failures = [var.node_pools]
}
