output "network" {
  value = {
    vpc_id             = module.network.vpc_id
    private_subnet_ids = module.network.private_subnet_ids
  }
}

output "clusters" {
  value = {
    for name, cluster in module.eks : name => {
      name                       = cluster.cluster_name
      endpoint                   = cluster.endpoint
      certificate_authority_data = cluster.certificate_authority_data
      node_security_group_id     = cluster.node_security_group_id
      node_pools                 = keys(var.clusters[name].node_pools)
    }
  }
}

output "postgres" {
  value = {
    endpoint               = module.data.db_endpoint
    credentials_secret_arn = module.data.db_secret_arn
  }
}

output "messaging" {
  value = {
    arn       = module.data.mq_arn
    endpoints = module.data.mq_endpoints
  }
}

output "buckets" {
  value = module.data.bucket_names
}

output "repositories" {
  value = module.data.ecr_repository_urls
}


output "bootstrap" {
  value = var.delivery_artifact_bucket == null ? null : {
    project_name           = module.cluster_bootstrap[0].project_name
    role_arn               = module.cluster_bootstrap[0].role_arn
    grafana_secret_arn     = module.cluster_bootstrap[0].grafana_secret_arn
    grafana_api_secret_arn = module.cluster_bootstrap[0].grafana_api_secret_arn
    github_secret_arn      = module.cluster_bootstrap[0].github_secret_arn
  }
}

output "workload_roles" {
  value = { for name, identity in module.workload_identity : name => identity.role_arn }
}
