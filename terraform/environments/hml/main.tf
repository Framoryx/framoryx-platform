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
