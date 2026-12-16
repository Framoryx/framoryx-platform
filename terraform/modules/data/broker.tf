resource "aws_security_group" "broker" {
  name_prefix = "${var.name}-rabbitmq-"
  description = "Acesso AMQPS pelos clientes autorizados"
  vpc_id      = var.vpc_id
  tags        = merge(var.tags, { Name = "${var.name}-rabbitmq" })
}

resource "aws_vpc_security_group_ingress_rule" "broker_clients" {
  for_each = var.client_security_group_ids

  security_group_id            = aws_security_group.broker.id
  referenced_security_group_id = each.value
  description                  = "AMQPS dos clientes autorizados"
  ip_protocol                  = "tcp"
  from_port                    = 5671
  to_port                      = 5671
}

resource "aws_vpc_security_group_ingress_rule" "broker_cluster" {
  count = var.mq_deployment_mode == "CLUSTER_MULTI_AZ" ? 1 : 0

  security_group_id            = aws_security_group.broker.id
  referenced_security_group_id = aws_security_group.broker.id
  description                  = "Comunicacao interna dos nos do broker"
  ip_protocol                  = "-1"
}

resource "aws_vpc_security_group_egress_rule" "broker_cluster" {
  count = var.mq_deployment_mode == "CLUSTER_MULTI_AZ" ? 1 : 0

  security_group_id            = aws_security_group.broker.id
  referenced_security_group_id = aws_security_group.broker.id
  description                  = "Comunicacao interna dos nos do broker"
  ip_protocol                  = "-1"
}

resource "aws_mq_broker" "broker" {
  broker_name                = "${var.name}-rabbitmq"
  engine_type                = "RabbitMQ"
  engine_version             = var.mq_engine_version
  host_instance_type         = var.mq_instance_type
  deployment_mode            = var.mq_deployment_mode
  publicly_accessible        = false
  subnet_ids                 = var.mq_deployment_mode == "SINGLE_INSTANCE" ? [var.subnet_ids[0]] : slice(var.subnet_ids, 0, 3)
  security_groups            = [aws_security_group.broker.id]
  auto_minor_version_upgrade = true
  apply_immediately          = false
  tags                       = var.tags

  encryption_options {
    use_aws_owned_key = true
  }

  user {
    username = var.mq_username
    password = var.mq_password
  }

  logs {
    general = true
  }
}
