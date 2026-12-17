# The way out, for the few tasks that must reach the internet, and nothing else: egress subnets whose only route out is
# one NAT gateway (in public subnets with an internet gateway). Made only when something needs it:
#   the dashboard's sign-in proxy (your identity provider), the price check (Cost Explorer has no VPC endpoint).
# The door, admin, runner, database and Redis stay in the private subnets: their route table has no route out.
locals {
  outbound_on  = var.price_check || local.jwks_on # jobs that reach the internet: the price check, the issuers' keys
  egress_on    = local.dash_on || local.desk_on || local.outbound_on
  egress_cidrs = { for i, z in var.availability_zones : z => cidrsubnet(var.vpc_cidr, 4, 2 + i) }
  public_cidrs = { for i, z in var.availability_zones : z => cidrsubnet(var.vpc_cidr, 8, 64 + i) }
}

resource "aws_internet_gateway" "this" {
  count  = local.egress_on ? 1 : 0
  vpc_id = aws_vpc.this.id
  tags   = { Name = var.name }
}

resource "aws_subnet" "public" {
  for_each          = local.egress_on ? local.public_cidrs : {}
  vpc_id            = aws_vpc.this.id
  availability_zone = each.key
  cidr_block        = each.value
  tags              = { Name = "${var.name}-public-${each.key}" }
}

resource "aws_route_table" "public" {
  count  = local.egress_on ? 1 : 0
  vpc_id = aws_vpc.this.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.this[0].id
  }
  tags = { Name = "${var.name}-public" }
}

resource "aws_route_table_association" "public" {
  for_each       = aws_subnet.public
  subnet_id      = each.value.id
  route_table_id = aws_route_table.public[0].id
}

resource "aws_eip" "nat" {
  count  = local.egress_on ? 1 : 0
  domain = "vpc"
  tags   = { Name = "${var.name}-nat" }
}

# one NAT gateway, in the first zone: what goes out is small (sign-in, a weekly bill, keys); a second one doubles the cost
resource "aws_nat_gateway" "this" {
  count         = local.egress_on ? 1 : 0
  allocation_id = aws_eip.nat[0].id
  subnet_id     = aws_subnet.public[var.availability_zones[0]].id
  tags          = { Name = var.name }
  depends_on    = [aws_internet_gateway.this]
}

resource "aws_subnet" "egress" {
  for_each          = local.egress_on ? local.egress_cidrs : {}
  vpc_id            = aws_vpc.this.id
  availability_zone = each.key
  cidr_block        = each.value
  tags              = { Name = "${var.name}-egress-${each.key}" }
}

resource "aws_route_table" "egress" {
  count  = local.egress_on ? 1 : 0
  vpc_id = aws_vpc.this.id
  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.this[0].id
  }
  tags = { Name = "${var.name}-egress" }
}

resource "aws_route_table_association" "egress" {
  for_each       = aws_subnet.egress
  subnet_id      = each.value.id
  route_table_id = aws_route_table.egress[0].id
}

# jobs that run in the egress subnets (the price check, the issuers' keys): inside the VPC, and HTTPS out
resource "aws_security_group" "outbound" {
  count       = local.outbound_on ? 1 : 0
  name        = "${var.name}-outbound"
  description = "OneDoorAI jobs that reach the internet (HTTPS only)"
  vpc_id      = aws_vpc.this.id
}

resource "aws_vpc_security_group_egress_rule" "outbound_inside" {
  count             = local.outbound_on ? 1 : 0
  security_group_id = aws_security_group.outbound[0].id
  cidr_ipv4         = var.vpc_cidr
  ip_protocol       = "-1"
}

resource "aws_vpc_security_group_egress_rule" "outbound_https" {
  count             = local.outbound_on ? 1 : 0
  security_group_id = aws_security_group.outbound[0].id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

# the price check reads the usage records (the read-only user)
resource "aws_vpc_security_group_ingress_rule" "db_from_outbound" {
  count                        = local.outbound_on ? 1 : 0
  security_group_id            = aws_security_group.this["db"].id
  referenced_security_group_id = aws_security_group.outbound[0].id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}
