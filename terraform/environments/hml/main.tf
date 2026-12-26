module "network" {
  source             = "../../modules/network"
  name               = var.name_prefix
  vpc_cidr           = var.vpc_cidr
  availability_zones = var.availability_zones
  nat_mode           = var.nat_mode
  tags               = {}
}

module "eks" {
  source               = "../../modules/eks"
  for_each             = var.clusters
  name                 = "${var.name_prefix}-${each.key}"
  subnet_ids           = module.network.private_subnet_ids
  kubernetes_version   = var.kubernetes_version
  admin_principal_arns = var.admin_principal_arns
  public_access_cidrs  = each.value.public_access_cidrs
  node_pools           = each.value.node_pools
  addon_versions       = var.eks_addon_versions
  tags                 = {}
}

module "data" {
  source                        = "../../modules/data"
  name                          = var.name_prefix
  vpc_id                        = module.network.vpc_id
  subnet_ids                    = module.network.private_subnet_ids
  client_security_group_ids     = { for name, cluster in module.eks : name => cluster.node_security_group_id }
  rds_engine_version            = var.rds_engine_version
  rds_instance_class            = var.rds_instance_class
  rds_multi_az                  = var.rds_multi_az
  rds_final_snapshot_identifier = var.rds_final_snapshot_identifier
  mq_engine_version             = var.mq_engine_version
  mq_instance_type              = var.mq_instance_type
  mq_deployment_mode            = var.mq_deployment_mode
  mq_username                   = var.mq_username
  mq_password                   = var.mq_password
  s3_bucket_names               = var.artifact_bucket_names
  ecr_repositories              = var.ecr_repositories
  tags                          = {}
}


module "cluster_bootstrap" {
  count          = var.delivery_artifact_bucket == null ? 0 : 1
  source         = "../../modules/cluster-bootstrap"
  name           = "${var.name_prefix}-bootstrap"
  aws_region     = var.aws_region
  aws_account_id = var.aws_account_id
  vpc_id         = module.network.vpc_id
  vpc_cidr       = var.vpc_cidr
  subnet_ids     = module.network.private_subnet_ids
  clusters = { for name, cluster in module.eks : name => {
    name                       = cluster.cluster_name
    endpoint                   = cluster.endpoint
    certificate_authority_data = cluster.certificate_authority_data
    node_security_group_id     = cluster.node_security_group_id
  } }
  artifact_bucket_name = var.delivery_artifact_bucket
  artifact_kms_key_arn = var.delivery_artifact_key_arn
}

module "workload_identity" {
  for_each        = var.workload_identities
  source          = "../../modules/workload-identity"
  name            = "${var.name_prefix}-${each.key}"
  aws_region      = var.aws_region
  aws_account_id  = var.aws_account_id
  cluster_name    = module.eks[each.value.cluster].cluster_name
  namespace       = each.value.namespace
  service_account = each.value.service_account
  s3_permissions  = each.value.s3_permissions
  secret_arns     = each.value.secret_arns
  s3_kms_keys     = { for bucket in keys(each.value.s3_permissions) : bucket => module.data.object_key_arn if contains(values(var.artifact_bucket_names), bucket) }
}
