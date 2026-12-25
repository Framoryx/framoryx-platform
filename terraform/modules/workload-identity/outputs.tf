output "role_arn" {
  value = aws_iam_role.workload.arn
}

output "association_id" {
  value = aws_eks_pod_identity_association.workload.association_id
}
