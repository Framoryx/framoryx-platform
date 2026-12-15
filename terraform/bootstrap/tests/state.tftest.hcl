mock_provider "aws" {
  override_during = plan

  mock_resource "aws_kms_key" {
    defaults = {
      arn = "arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000000"
    }
  }

  mock_resource "aws_s3_bucket" {
    defaults = {
      arn = "arn:aws:s3:::framoryx-test-state"
    }
  }
}

variables {
  aws_region        = "us-east-1"
  aws_account_id    = "123456789012"
  state_bucket_name = "framoryx-test-state"
}

run "state_is_versioned_private_and_encrypted" {
  command = plan

  assert {
    condition     = aws_s3_bucket_versioning.state.versioning_configuration[0].status == "Enabled"
    error_message = "O estado remoto precisa preservar versões."
  }

  assert {
    condition = (
      aws_s3_bucket_public_access_block.state.block_public_acls &&
      aws_s3_bucket_public_access_block.state.block_public_policy &&
      aws_s3_bucket_public_access_block.state.ignore_public_acls &&
      aws_s3_bucket_public_access_block.state.restrict_public_buckets
    )
    error_message = "O bucket de estado deve bloquear todas as formas de acesso público."
  }

  assert {
    condition     = aws_kms_key.state.enable_key_rotation
    error_message = "A chave do estado deve ter rotação habilitada."
  }

  assert {
    condition     = !aws_s3_bucket.state.force_destroy
    error_message = "A remoção do bucket não pode descartar o estado automaticamente."
  }

  assert {
    condition     = output.backend_config.encrypt && output.backend_config.use_lockfile
    error_message = "A configuração do backend deve exigir criptografia e bloqueio do estado."
  }

  assert {
    condition     = output.backend_config.key == "hml/terraform.tfstate"
    error_message = "A base deste repositório deve preparar somente o estado de HML."
  }
}

run "reject_invalid_account" {
  command = plan

  variables {
    aws_account_id = "not-an-account"
  }

  expect_failures = [var.aws_account_id]
}
