mock_provider "aws" {
  override_during = plan
  mock_data "aws_partition" {
    defaults = { partition = "aws" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/bootstrap" }
  }
  mock_resource "aws_security_group" {
    defaults = { id = "sg-0123456789abcdef0" }
  }
  mock_resource "aws_cloudwatch_log_group" {
    defaults = { arn = "arn:aws:logs:us-east-1:123456789012:log-group:/aws/codebuild/framoryx-test-bootstrap" }
  }
  mock_resource "aws_secretsmanager_secret" {
    defaults = { arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:bootstrap-token" }
  }
}

variables {
  name                     = "framoryx-test-bootstrap"
  aws_region               = "us-east-1"
  aws_account_id           = "123456789012"
  vpc_id                   = "vpc-0123456789abcdef0"
  vpc_cidr                 = "10.40.0.0/16"
  subnet_ids               = ["subnet-0123456789abcdef0", "subnet-0123456789abcdef1"]
  artifact_bucket_name     = "framoryx-test-artifacts"
  artifact_kms_key_arn     = "arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000000"
  permissions_boundary_arn = "arn:aws:iam::123456789012:policy/framoryx-boundary"
  clusters = {
    hml-1 = {
      name                       = "framoryx-hml-1"
      endpoint                   = "https://cluster.eks.example.invalid"
      certificate_authority_data = "bW9jaw=="
      node_security_group_id     = "sg-0123456789abcdef1"
    }
  }
}

run "bootstrap_is_private_bounded_and_uses_external_tokens" {
  command = plan

  assert {
    condition     = aws_codebuild_project.executor.source[0].type == "NO_SOURCE" && aws_codebuild_project.executor.artifacts[0].type == "NO_ARTIFACTS"
    error_message = "O executor deve usar somente o bundle imutável, sem fonte ou artefato implícitos."
  }
  assert {
    condition     = aws_codebuild_project.executor.build_timeout == 30 && aws_codebuild_project.executor.concurrent_build_limit == 1 && !aws_codebuild_project.executor.environment[0].privileged_mode
    error_message = "O executor exige prazo limitado, uma execução concorrente e modo não privilegiado."
  }
  assert {
    condition     = toset(aws_codebuild_project.executor.vpc_config[0].subnets) == toset(var.subnet_ids) && aws_vpc_security_group_ingress_rule.cluster_api["hml-1"].from_port == 443 && aws_vpc_security_group_ingress_rule.cluster_api["hml-1"].referenced_security_group_id == aws_security_group.executor.id
    error_message = "A API privada deve aceitar somente HTTPS do SG de bootstrap nas subnets fornecidas."
  }
  assert {
    condition     = alltrue([for item in aws_codebuild_project.executor.environment[0].environment_variable : item.type == "SECRETS_MANAGER" if contains(["GRAFANA_CLOUD_TOKEN", "GRAFANA_CLOUD_API_TOKEN", "GITHUB_DISCOVERY_TOKEN"], item.name)])
    error_message = "Os tokens devem ser referências Secrets Manager, nunca valores no estado."
  }
  assert {
    condition     = aws_iam_role.executor.permissions_boundary == var.permissions_boundary_arn && jsondecode(aws_iam_role.executor.assume_role_policy).Statement[0].Condition.ArnEquals["aws:SourceArn"] == "arn:aws:codebuild:us-east-1:123456789012:project/framoryx-test-bootstrap"
    error_message = "A role deve preservar a boundary e confiar somente no projeto CodeBuild correto."
  }
  assert {
    condition     = length([for statement in jsondecode(aws_iam_role_policy.executor.policy).Statement : statement if statement.Sid == "ReadBootstrapBundle" && statement.Resource == "arn:aws:s3:::framoryx-test-artifacts/bootstrap/*"]) == 1
    error_message = "O executor não pode ler o estado ou outros prefixos do bucket."
  }
  assert {
    condition     = length([for statement in jsondecode(aws_iam_role_policy.executor.policy).Statement : statement if statement.Sid == "AuthorizeCodebuildNetworkInterface" && try(statement.Condition.StringEquals["ec2:AuthorizedService"], "") == "codebuild.amazonaws.com"]) == 1
    error_message = "A autorização ENI deve ser exclusiva ao serviço CodeBuild nas subnets selecionadas."
  }
  assert {
    condition     = aws_eks_access_policy_association.executor["hml-1"].access_scope[0].type == "cluster" && length(aws_eks_access_entry.executor) == length(var.clusters)
    error_message = "Cada destino exige entrada de acesso para o executor de bootstrap."
  }
  assert {
    condition     = aws_cloudwatch_log_group.executor.retention_in_days == 14 && aws_secretsmanager_secret.grafana.recovery_window_in_days == 7
    error_message = "Logs e metadados de segredos precisam de retenção e recuperação explícitas."
  }
}

run "reject_missing_cluster_inventory" {
  command = plan
  variables { clusters = {} }
  expect_failures = [var.clusters]
}

run "reject_missing_private_subnets" {
  command = plan
  variables { subnet_ids = [] }
  expect_failures = [var.subnet_ids]
}
