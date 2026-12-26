mock_provider "aws" {
  override_during = plan
  mock_data "aws_partition" {
    defaults = { partition = "aws" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/framoryx-test-worker" }
  }
}

variables {
  name                     = "framoryx-test-worker"
  aws_region               = "us-east-1"
  aws_account_id           = "123456789012"
  cluster_name             = "framoryx-hml-1"
  namespace                = "sample-hml"
  service_account          = "sample-worker"
  permissions_boundary_arn = "arn:aws:iam::123456789012:policy/framoryx-boundary"
  s3_permissions = {
    framoryx-test-originals = { read = true, prefixes = ["originals/"] }
    framoryx-test-archives  = { write = true, prefixes = ["archives/"] }
  }
  s3_kms_keys = {
    framoryx-test-originals = "arn:aws:kms:us-east-1:123456789012:key/11111111-1111-1111-1111-111111111111"
    framoryx-test-archives  = "arn:aws:kms:us-east-1:123456789012:key/11111111-1111-1111-1111-111111111111"
  }
  secret_arns = ["arn:aws:secretsmanager:us-east-1:123456789012:secret:sample-worker-token"]
}

run "identity_is_bound_to_workload_and_selected_resources" {
  command = plan

  assert {
    condition     = jsondecode(aws_iam_role.workload.assume_role_policy).Statement[0].Principal.Service == "pods.eks.amazonaws.com" && toset(jsondecode(aws_iam_role.workload.assume_role_policy).Statement[0].Action) == toset(["sts:AssumeRole", "sts:TagSession"])
    error_message = "A identidade deve ser assumida apenas por EKS Pod Identity com session tags."
  }
  assert {
    condition     = jsondecode(aws_iam_role.workload.assume_role_policy).Statement[0].Condition.StringEquals["aws:RequestTag/kubernetes-namespace"] == var.namespace && jsondecode(aws_iam_role.workload.assume_role_policy).Statement[0].Condition.StringEquals["aws:RequestTag/kubernetes-service-account"] == var.service_account && jsondecode(aws_iam_role.workload.assume_role_policy).Statement[0].Condition.StringEquals["aws:RequestTag/eks-cluster-name"] == var.cluster_name && jsondecode(aws_iam_role.workload.assume_role_policy).Statement[0].Condition.StringEquals["aws:RequestTag/eks-cluster-arn"] == "arn:aws:eks:us-east-1:123456789012:cluster/framoryx-hml-1"
    error_message = "O trust deve limitar cluster, namespace e ServiceAccount."
  }
  assert {
    condition     = aws_eks_pod_identity_association.workload.cluster_name == var.cluster_name && aws_eks_pod_identity_association.workload.namespace == var.namespace && aws_eks_pod_identity_association.workload.service_account == var.service_account && aws_iam_role.workload.permissions_boundary == var.permissions_boundary_arn
    error_message = "A associação precisa corresponder ao workload e preservar a permissions boundary."
  }
  assert {
    condition     = length([for statement in jsondecode(aws_iam_role_policy.workload.policy).Statement : statement if contains(statement.Action, "s3:GetObject") && statement.Resource == ["arn:aws:s3:::framoryx-test-originals/originals/*"]]) == 1 && length([for statement in jsondecode(aws_iam_role_policy.workload.policy).Statement : statement if contains(statement.Action, "s3:PutObject") && statement.Resource == ["arn:aws:s3:::framoryx-test-archives/archives/*"]]) == 1
    error_message = "Leitura e escrita devem se limitar a buckets e prefixos explicitamente autorizados."
  }
  assert {
    condition     = alltrue([for statement in jsondecode(aws_iam_role_policy.workload.policy).Statement : !contains(statement.Action, "s3:DeleteObject") && !contains(statement.Action, "s3:*")]) && length([for statement in jsondecode(aws_iam_role_policy.workload.policy).Statement : statement if contains(statement.Action, "s3:ListBucket") && try(length(statement.Condition.StringLike["s3:prefix"]), 0) > 0]) == 2
    error_message = "A identidade não deve conceder exclusão, ações genéricas ou listagem fora dos prefixos."
  }
  assert {
    condition     = length([for statement in jsondecode(aws_iam_role_policy.workload.policy).Statement : statement if statement.Sid == "ReadSelectedSecrets" && jsonencode(statement.Resource) == jsonencode(sort(tolist(var.secret_arns)))]) == 1
    error_message = "A leitura de segredos precisa usar a lista exata de ARNs selecionados."
  }
}

run "reject_empty_permissions" {
  command = plan
  variables {
    s3_kms_keys    = {}
    s3_permissions = {}
    secret_arns    = []
  }
  expect_failures = [var.secret_arns]
}

run "reject_foreign_secret" {
  command = plan
  variables {
    secret_arns = ["arn:aws:secretsmanager:eu-west-1:123456789012:secret:foreign"]
  }
  expect_failures = [var.secret_arns]
}

run "reject_wildcard_prefix" {
  command = plan
  variables {
    s3_kms_keys = {}
    s3_permissions = {
      framoryx-test-objects = { read = true, prefixes = ["*"] }
    }
  }
  expect_failures = [var.s3_permissions]
}

run "reject_policy_variables_in_prefix" {
  command = plan
  variables {
    s3_kms_keys = {}
    s3_permissions = {
      framoryx-test-objects = { read = true, prefixes = ["$${aws:username}/"] }
    }
  }
  expect_failures = [var.s3_permissions]
}

run "reject_foreign_account_secret" {
  command = plan
  variables {
    secret_arns = ["arn:aws:secretsmanager:us-east-1:999999999999:secret:foreign"]
  }
  expect_failures = [var.secret_arns]
}

run "reject_invalid_service_account" {
  command = plan
  variables {
    service_account = "sample..worker"
  }
  expect_failures = [var.service_account]
}

run "kms_access_follows_s3_permissions_and_service" {
  command = plan
  assert {
    condition     = length([for item in jsondecode(aws_iam_role_policy.workload.policy).Statement : item if contains(item.Action, "kms:Decrypt") && item.Condition.StringEquals["kms:ViaService"] == "s3.us-east-1.amazonaws.com"]) == 2 && length([for item in jsondecode(aws_iam_role_policy.workload.policy).Statement : item if contains(item.Action, "kms:GenerateDataKey") && contains(item.Condition.StringLike["kms:EncryptionContext:aws:s3:arn"], "arn:aws:s3:::framoryx-test-archives")]) == 1
    error_message = "KMS deve restringir bucket e serviço, permitindo geração de chave somente na escrita."
  }
}
