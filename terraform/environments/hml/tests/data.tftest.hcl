mock_provider "aws" {
  override_during = plan

  mock_resource "aws_db_instance" {
    defaults = {
      master_user_secret = [{
        secret_arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:database"
      }]
    }
  }

  mock_resource "aws_s3_bucket" {
    defaults = {
      arn = "arn:aws:s3:::framoryx-test-object"
    }
  }
}

variables {
  name       = "framoryx-test"
  vpc_id     = "vpc-0123456789abcdef0"
  subnet_ids = ["subnet-0123456789abcdef0", "subnet-0123456789abcdef1"]
  client_security_group_ids = {
    hml-1 = "sg-0123456789abcdef0"
  }
  rds_engine_version = "17.7"
  mq_engine_version  = "3.13"
  mq_username        = "framoryx"
  mq_password        = join("", ["Teste", "Local", "123"])
  s3_bucket_names = {
    originals = "framoryx-test-originals"
    archives  = "framoryx-test-archives"
  }
  ecr_repositories = ["sample-api"]
}

run "data_services_are_private_and_protected" {
  command = plan

  module {
    source = "../../modules/data"
  }

  assert {
    condition     = !aws_db_instance.database.publicly_accessible && aws_db_instance.database.storage_encrypted
    error_message = "O PostgreSQL deve manter armazenamento criptografado e acesso privado."
  }

  assert {
    condition     = aws_db_instance.database.manage_master_user_password && aws_db_instance.database.deletion_protection && !aws_db_instance.database.skip_final_snapshot
    error_message = "O banco deve usar senha gerenciada e proteção contra exclusão sem snapshot."
  }

  assert {
    condition     = !aws_mq_broker.broker.publicly_accessible && length(aws_mq_broker.broker.subnet_ids) == 1
    error_message = "O broker inicial deve permanecer privado e usar a subnet do modo de instância única."
  }

  assert {
    condition     = aws_vpc_security_group_ingress_rule.database_clients["hml-1"].referenced_security_group_id == var.client_security_group_ids["hml-1"] && aws_vpc_security_group_ingress_rule.database_clients["hml-1"].from_port == 5432
    error_message = "O ingresso PostgreSQL deve restringir origem ao security group autorizado."
  }

  assert {
    condition     = aws_vpc_security_group_ingress_rule.broker_clients["hml-1"].referenced_security_group_id == var.client_security_group_ids["hml-1"] && aws_vpc_security_group_ingress_rule.broker_clients["hml-1"].from_port == 5671
    error_message = "O ingresso RabbitMQ deve restringir origem autorizada e usar AMQPS."
  }

  assert {
    condition     = alltrue([for block in aws_s3_bucket_public_access_block.objects : block.block_public_acls && block.block_public_policy && block.ignore_public_acls && block.restrict_public_buckets])
    error_message = "Os objetos devem bloquear acesso público."
  }

  assert {
    condition     = alltrue([for versioning in aws_s3_bucket_versioning.objects : versioning.versioning_configuration[0].status == "Enabled"])
    error_message = "Os buckets devem preservar versões dos objetos."
  }

  assert {
    condition     = aws_ecr_repository.images["sample-api"].image_tag_mutability == "IMMUTABLE" && aws_ecr_repository.images["sample-api"].image_scanning_configuration[0].scan_on_push
    error_message = "O repositório solicitado deve preservar tags e verificar imagens publicadas."
  }
}

run "mq_multi_az_requires_three_subnets" {
  command = plan

  module {
    source = "../../modules/data"
  }

  variables {
    mq_deployment_mode = "CLUSTER_MULTI_AZ"
    mq_instance_type   = "mq.m5.large"
  }

  expect_failures = [var.mq_deployment_mode]
}
