data "aws_partition" "current" {}

locals {
  bucket_permissions = flatten([
    for bucket, permission in var.s3_permissions : concat([
      {
        Sid      = "List${substr(sha256(bucket), 0, 12)}"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = "arn:${data.aws_partition.current.partition}:s3:::${bucket}"
        Condition = {
          StringLike = { "s3:prefix" = [for prefix in permission.prefixes : "${prefix}*"] }
        }
      }
      ], permission.read ? [{
        Sid      = "Read${substr(sha256(bucket), 0, 12)}"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:GetObjectVersion"]
        Resource = [for prefix in permission.prefixes : "arn:${data.aws_partition.current.partition}:s3:::${bucket}/${prefix}*"]
        }] : [], permission.write ? [{
        Sid      = "Write${substr(sha256(bucket), 0, 12)}"
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"]
        Resource = [for prefix in permission.prefixes : "arn:${data.aws_partition.current.partition}:s3:::${bucket}/${prefix}*"]
    }] : [])
  ])
  kms_permissions = [for bucket, arn in var.s3_kms_keys : {
    Sid      = "Key${substr(sha256(bucket), 0, 12)}"
    Effect   = "Allow"
    Action   = concat(["kms:Decrypt"], var.s3_permissions[bucket].write ? ["kms:GenerateDataKey"] : [])
    Resource = arn
    Condition = {
      StringEquals = { "kms:ViaService" = "s3.${var.aws_region}.amazonaws.com" }
      StringLike = { "kms:EncryptionContext:aws:s3:arn" = concat(
        ["arn:${data.aws_partition.current.partition}:s3:::${bucket}"],
        [for prefix in var.s3_permissions[bucket].prefixes : "arn:${data.aws_partition.current.partition}:s3:::${bucket}/${prefix}*"]
      ) }
    }
  }]
  secret_permissions = length(var.secret_arns) > 0 ? [{
    Sid      = "ReadSelectedSecrets"
    Effect   = "Allow"
    Action   = ["secretsmanager:GetSecretValue"]
    Resource = sort(tolist(var.secret_arns))
  }] : []
}

resource "aws_iam_role" "workload" {
  name                 = var.name
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = ["sts:AssumeRole", "sts:TagSession"]
      Principal = { Service = "pods.eks.amazonaws.com" }
      Condition = {
        StringEquals = {
          "aws:RequestTag/eks-cluster-name"           = var.cluster_name
          "aws:RequestTag/eks-cluster-arn"            = "arn:${data.aws_partition.current.partition}:eks:${var.aws_region}:${var.aws_account_id}:cluster/${var.cluster_name}"
          "aws:RequestTag/kubernetes-namespace"       = var.namespace
          "aws:RequestTag/kubernetes-service-account" = var.service_account
        }
      }
    }]
  })
  tags = var.tags
}

resource "aws_iam_role_policy" "workload" {
  name = "workload"
  role = aws_iam_role.workload.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = concat(local.bucket_permissions, local.secret_permissions, local.kms_permissions)
  })
}

resource "aws_eks_pod_identity_association" "workload" {
  cluster_name    = var.cluster_name
  namespace       = var.namespace
  service_account = var.service_account
  role_arn        = aws_iam_role.workload.arn
  tags            = var.tags
}
