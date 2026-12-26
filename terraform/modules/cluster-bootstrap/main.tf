data "aws_partition" "current" {}

locals {
  project_arn   = "arn:${data.aws_partition.current.partition}:codebuild:${var.aws_region}:${var.aws_account_id}:project/${var.name}"
  bucket_arn    = "arn:${data.aws_partition.current.partition}:s3:::${var.artifact_bucket_name}"
  cluster_arns  = [for cluster in values(var.clusters) : "arn:${data.aws_partition.current.partition}:eks:${var.aws_region}:${var.aws_account_id}:cluster/${cluster.name}"]
  subnet_arns   = [for id in var.subnet_ids : "arn:${data.aws_partition.current.partition}:ec2:${var.aws_region}:${var.aws_account_id}:subnet/${id}"]
  eni_arn       = "arn:${data.aws_partition.current.partition}:ec2:${var.aws_region}:${var.aws_account_id}:network-interface/*"
  resolver_cidr = "${cidrhost(var.vpc_cidr, 2)}/32"
}

resource "aws_security_group" "executor" {
  name_prefix = "${var.name}-"
  description = "Executor privado e temporario do bootstrap Kubernetes"
  vpc_id      = var.vpc_id
  tags        = var.tags
}

resource "aws_vpc_security_group_egress_rule" "https" {
  security_group_id = aws_security_group.executor.id
  description       = "HTTPS para APIs AWS, repositorios de ferramentas e API privada EKS"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "dns" {
  for_each          = toset(["tcp", "udp"])
  security_group_id = aws_security_group.executor.id
  description       = "Resolucao pelo DNS da VPC"
  cidr_ipv4         = local.resolver_cidr
  ip_protocol       = each.key
  from_port         = 53
  to_port           = 53
}

resource "aws_vpc_security_group_ingress_rule" "cluster_api" {
  for_each                     = var.clusters
  security_group_id            = each.value.node_security_group_id
  referenced_security_group_id = aws_security_group.executor.id
  description                  = "Bootstrap pela API EKS privada"
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}

resource "aws_secretsmanager_secret" "grafana" {
  name                    = "${var.name}/grafana-cloud"
  description             = "Token Grafana Cloud fornecido pela organizacao fora do estado Terraform"
  recovery_window_in_days = 7
  tags                    = var.tags
}

resource "aws_secretsmanager_secret" "github" {
  name                    = "${var.name}/github-discovery"
  description             = "Token de descoberta GitOps fornecido pela organizacao fora do estado Terraform"
  recovery_window_in_days = 7
  tags                    = var.tags
}

resource "aws_secretsmanager_secret" "grafana_api" {
  name                    = "${var.name}/grafana-api"
  description             = "Token da API Grafana Cloud fornecido fora do estado Terraform"
  recovery_window_in_days = 7
  tags                    = var.tags
}

resource "aws_cloudwatch_log_group" "executor" {
  name              = "/aws/codebuild/${var.name}"
  retention_in_days = 14
  tags              = var.tags
}

resource "aws_iam_role" "executor" {
  name                 = var.name
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "codebuild.amazonaws.com" }
      Condition = {
        StringEquals = { "aws:SourceAccount" = var.aws_account_id }
        ArnEquals    = { "aws:SourceArn" = local.project_arn }
      }
    }]
  })
  tags = var.tags
}

resource "aws_iam_role_policy" "executor" {
  name = "bootstrap"
  role = aws_iam_role.executor.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "DescribeVpc"
        Effect   = "Allow"
        Action   = ["ec2:DescribeDhcpOptions", "ec2:DescribeNetworkInterfaces", "ec2:DescribeSubnets", "ec2:DescribeSecurityGroups", "ec2:DescribeVpcs"]
        Resource = "*"
      },
      {
        Sid      = "CreateNetworkInterface"
        Effect   = "Allow"
        Action   = ["ec2:CreateNetworkInterface"]
        Resource = concat([local.eni_arn, "arn:${data.aws_partition.current.partition}:ec2:${var.aws_region}:${var.aws_account_id}:security-group/${aws_security_group.executor.id}"], local.subnet_arns)
      },
      {
        Sid      = "DeleteNetworkInterface"
        Effect   = "Allow"
        Action   = ["ec2:DeleteNetworkInterface"]
        Resource = local.eni_arn
      },
      {
        Sid      = "AuthorizeCodebuildNetworkInterface"
        Effect   = "Allow"
        Action   = ["ec2:CreateNetworkInterfacePermission"]
        Resource = local.eni_arn
        Condition = {
          StringEquals = { "ec2:AuthorizedService" = "codebuild.amazonaws.com" }
          ArnEquals    = { "ec2:Subnet" = local.subnet_arns }
        }
      },
      {
        Sid      = "ReadBootstrapBundle"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:GetObjectVersion"]
        Resource = "${local.bucket_arn}/bootstrap/*"
      },
      {
        Sid      = "DecryptBootstrapBundle"
        Effect   = "Allow"
        Action   = ["kms:Decrypt"]
        Resource = var.artifact_kms_key_arn
        Condition = {
          StringEquals = { "kms:ViaService" = "s3.${var.aws_region}.amazonaws.com" }
          StringLike   = { "kms:EncryptionContext:aws:s3:arn" = [local.bucket_arn, "${local.bucket_arn}/bootstrap/*"] }
        }
      },
      {
        Sid      = "ReadBootstrapTokens"
        Effect   = "Allow"
        Action   = ["secretsmanager:GetSecretValue"]
        Resource = [aws_secretsmanager_secret.grafana.arn, aws_secretsmanager_secret.github.arn, aws_secretsmanager_secret.grafana_api.arn]
      },
      {
        Sid      = "DescribeTargetClusters"
        Effect   = "Allow"
        Action   = ["eks:DescribeCluster"]
        Resource = local.cluster_arns
      },
      {
        Sid      = "WriteBootstrapLogs"
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.executor.arn}:*"
      }
    ]
  })
}

resource "aws_eks_access_entry" "executor" {
  for_each      = var.clusters
  cluster_name  = each.value.name
  principal_arn = aws_iam_role.executor.arn
  type          = "STANDARD"
  tags          = var.tags
}

resource "aws_eks_access_policy_association" "executor" {
  for_each      = var.clusters
  cluster_name  = each.value.name
  principal_arn = aws_eks_access_entry.executor[each.key].principal_arn
  policy_arn    = "arn:${data.aws_partition.current.partition}:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
  access_scope {
    type = "cluster"
  }
}

resource "aws_codebuild_project" "executor" {
  name                   = var.name
  description            = "Bootstrap Kubernetes por bundle imutavel, sem exposicao publica da API"
  service_role           = aws_iam_role.executor.arn
  build_timeout          = 30
  queued_timeout         = 5
  concurrent_build_limit = 1

  artifacts {
    type = "NO_ARTIFACTS"
  }

  environment {
    compute_type                = "BUILD_GENERAL1_SMALL"
    image                       = "aws/codebuild/standard:8.0"
    type                        = "LINUX_CONTAINER"
    privileged_mode             = false
    image_pull_credentials_type = "CODEBUILD"

    environment_variable {
      name  = "ARTIFACT_BUCKET"
      value = var.artifact_bucket_name
    }
    environment_variable {
      name  = "AWS_DEFAULT_REGION"
      value = var.aws_region
    }
    environment_variable {
      name  = "BUNDLE_KEY"
      value = ""
    }
    environment_variable {
      name  = "BUNDLE_VERSION"
      value = ""
    }
    environment_variable {
      name  = "BUNDLE_SHA256"
      value = ""
    }
    environment_variable {
      name  = "GRAFANA_CLOUD_TOKEN"
      type  = "SECRETS_MANAGER"
      value = "${aws_secretsmanager_secret.grafana.arn}:token"
    }
    environment_variable {
      name  = "GRAFANA_CLOUD_API_TOKEN"
      type  = "SECRETS_MANAGER"
      value = "${aws_secretsmanager_secret.grafana_api.arn}:token"
    }
    environment_variable {
      name  = "GITHUB_DISCOVERY_TOKEN"
      type  = "SECRETS_MANAGER"
      value = "${aws_secretsmanager_secret.github.arn}:token"
    }
  }

  source {
    type      = "NO_SOURCE"
    buildspec = local.buildspec
  }

  vpc_config {
    vpc_id             = var.vpc_id
    subnets            = var.subnet_ids
    security_group_ids = [aws_security_group.executor.id]
  }

  logs_config {
    cloudwatch_logs {
      group_name  = aws_cloudwatch_log_group.executor.name
      stream_name = "bootstrap"
    }
    s3_logs {
      status = "DISABLED"
    }
  }

  tags       = var.tags
  depends_on = [aws_iam_role_policy.executor, aws_eks_access_policy_association.executor]
}
