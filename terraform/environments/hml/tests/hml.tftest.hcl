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
      arn                   = "arn:aws:eks:us-east-1:123456789012:cluster/mock"
      endpoint              = "https://test.us-east-1.eks.amazonaws.com"
      certificate_authority = [{ data = "bW9jay1jYQ==" }]
      vpc_config = {
        cluster_security_group_id = "sg-0123456789abcdef0"
      }
    }
  }

  mock_resource "aws_db_instance" {
    defaults = {
      endpoint = "database.example.invalid:5432"
      master_user_secret = [{
        secret_arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:database"
      }]
    }
  }
}

variables {
  aws_region           = "us-east-1"
  aws_account_id       = "123456789012"
  availability_zones   = ["us-east-1a", "us-east-1b"]
  kubernetes_version   = "1.35"
  admin_principal_arns = ["arn:aws:iam::123456789012:role/hml-admin"]
  rds_engine_version   = "17.7"
  mq_engine_version    = "3.13"
  mq_password          = join("", ["Teste", "Local", "123"])
  artifact_bucket_names = {
    originals = "framoryx-test-originals"
    archives  = "framoryx-test-archives"
  }
}

run "default_hml_has_one_cluster_and_explicit_storage" {
  command = plan

  assert {
    condition     = keys(output.clusters) == ["hml-1"]
    error_message = "O ambiente deve iniciar com um único cluster identificado de forma estável."
  }

  assert {
    condition     = length(output.network.private_subnet_ids) == 2
    error_message = "O ambiente deve oferecer subnets privadas nas duas zonas configuradas."
  }

  assert {
    condition     = keys(output.buckets) == ["archives", "originals"]
    error_message = "O ambiente deve expor as duas finalidades de armazenamento aprovadas."
  }

  assert {
    condition     = length(output.repositories) == 0
    error_message = "A plataforma não deve manter um catálogo implícito de imagens das aplicações."
  }
}

run "reject_empty_cluster_inventory" {
  command = plan

  variables {
    clusters = {}
  }

  expect_failures = [var.clusters]
}

run "reject_invalid_account" {
  command = plan

  variables {
    aws_account_id = "invalid-account"
  }

  expect_failures = [var.aws_account_id]
}

run "cluster_inventory_can_expand_without_changing_existing_names" {
  command = plan

  variables {
    clusters = {
      hml-1 = {
        node_pools = {
          system = {
            instance_types = ["t3.medium"]
            min_size       = 1
            max_size       = 2
            desired_size   = 1
            disk_size      = 30
          }
        }
      }
      hml-2 = {
        node_pools = {
          system = {
            instance_types = ["t3.medium"]
            min_size       = 1
            max_size       = 2
            desired_size   = 1
            disk_size      = 30
          }
        }
      }
    }
  }

  assert {
    condition     = keys(output.clusters) == ["hml-1", "hml-2"]
    error_message = "O inventário deve permitir um segundo cluster sem renomear o primeiro."
  }

  assert {
    condition     = output.clusters["hml-1"].name != output.clusters["hml-2"].name
    error_message = "Cada cluster precisa de identidade independente no ambiente."
  }
}


run "delivery_bootstrap_and_workload_identity_are_composed" {
  command = plan
  variables {
    delivery_artifact_bucket  = "framoryx-hml-123456789012-us-east-1-delivery"
    delivery_artifact_key_arn = "arn:aws:kms:us-east-1:123456789012:key/12345678-1234-1234-1234-123456789012"
    workload_identities = {
      example = {
        cluster         = "hml-1"
        namespace       = "framoryx-hml"
        service_account = "example"
        s3_permissions  = { "framoryx-test-originals" = { read = true } }
      }
    }
  }
  assert {
    condition     = output.bootstrap.project_name == "framoryx-hml-bootstrap"
    error_message = "O executor deve ser provisionado no ambiente quando o bucket de entrega está configurado."
  }
  assert {
    condition     = keys(output.workload_roles) == ["example"]
    error_message = "As identidades devem vir da entrada de workloads, sem catálogo fixo."
  }
}
