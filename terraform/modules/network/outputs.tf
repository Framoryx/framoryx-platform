output "vpc_id" {
  value = aws_vpc.this.id
}

output "private_subnet_ids" {
  value = [for zone in sort(var.availability_zones) : aws_subnet.private[zone].id]
}

output "private_subnet_cidrs" {
  value = [for zone in sort(var.availability_zones) : aws_subnet.private[zone].cidr_block]
}

output "public_subnet_ids" {
  value = [for zone in sort(var.availability_zones) : aws_subnet.public[zone].id]
}
