# The AWS lab: one small network, one On-Demand server with k3s, and what the autopilot needs to
# order Spot servers itself. 'make aws-up' applies this, 'make aws-down' destroys it.

terraform {
  required_version = ">= 1.10"
  required_providers {
    aws    = { source = "hashicorp/aws", version = "~> 6.0" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
  backend "local" {
    path = "../.ninelives/aws.tfstate" # Holds the cluster's join token. Never in Git.
  }
}

variable "region" { default = "ap-south-1" }
variable "zone" { default = "a" }
variable "k3s_version" { default = "v1.35.5+k3s1" }
variable "my_ip" { description = "The only address that may reach the lab." }
variable "ssh_public_key" {}

provider "aws" {
  region = var.region
  default_tags { tags = { project = "ninelives" } }
}

locals {
  home_ip = "10.90.0.10"
  # Nobody has to remember the lab: every server deletes itself after this long.
  lifetime_minutes = 300
}

# --- Network. No NAT gateway and no load balancer: both cost money by the hour. ---

resource "aws_vpc" "lab" {
  cidr_block           = "10.90.0.0/24"
  enable_dns_hostnames = true
  tags                 = { Name = "ninelives" }
}

resource "aws_internet_gateway" "lab" {
  vpc_id = aws_vpc.lab.id
}

resource "aws_subnet" "lab" {
  vpc_id                  = aws_vpc.lab.id
  cidr_block              = aws_vpc.lab.cidr_block
  availability_zone       = "${var.region}${var.zone}"
  map_public_ip_on_launch = true
  tags                    = { Name = "ninelives" }
}

resource "aws_route_table" "lab" {
  vpc_id = aws_vpc.lab.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.lab.id
  }
}

resource "aws_route_table_association" "lab" {
  subnet_id      = aws_subnet.lab.id
  route_table_id = aws_route_table.lab.id
}

resource "aws_security_group" "lab" {
  name_prefix = "ninelives-"
  description = "Open to the laptop and to the lab itself, and to nobody else"
  vpc_id      = aws_vpc.lab.id

  dynamic "ingress" {
    for_each = { ssh = 22, web = 80, kubernetes = 6443 }
    content {
      description = ingress.key
      from_port   = ingress.value
      to_port     = ingress.value
      protocol    = "tcp"
      cidr_blocks = ["${var.my_ip}/32"]
    }
  }
  ingress {
    description = "between the servers"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    self        = true
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# --- Servers ---

data "aws_ssm_parameter" "image" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

resource "random_password" "join" {
  length  = 48
  special = false
}

resource "aws_key_pair" "laptop" {
  key_name_prefix = "ninelives-"
  public_key      = var.ssh_public_key
}

resource "aws_instance" "home" {
  ami                                  = data.aws_ssm_parameter.image.insecure_value
  instance_type                        = "t3.medium"
  subnet_id                            = aws_subnet.lab.id
  private_ip                           = local.home_ip
  vpc_security_group_ids               = [aws_security_group.lab.id]
  key_name                             = aws_key_pair.laptop.key_name
  iam_instance_profile                 = aws_iam_instance_profile.autopilot.name
  instance_initiated_shutdown_behavior = "terminate"
  user_data = templatefile("${path.module}/home.sh", {
    k3s_version = var.k3s_version, token = random_password.join.result,
    lifetime    = local.lifetime_minutes
  })
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1 # Ordinary pods cannot reach the server's role.
  }
  root_block_device {
    volume_size = 8
    volume_type = "gp3"
    encrypted   = true
  }
  volume_tags = { project = "ninelives" }
  tags        = { Name = "ninelives-home", home = "true" }
  depends_on  = [aws_route_table_association.lab]
}

# Terraform starts no Spot servers. The autopilot sees that 3 are missing and orders them.
resource "aws_launch_template" "server" {
  name_prefix                          = "ninelives-"
  image_id                             = data.aws_ssm_parameter.image.insecure_value
  instance_type                        = "t3.small"
  instance_initiated_shutdown_behavior = "terminate"
  user_data = base64encode(templatefile("${path.module}/server.sh", {
    k3s_version = var.k3s_version, token = random_password.join.result,
    lifetime    = local.lifetime_minutes, home_ip = local.home_ip
  }))
  network_interfaces {
    subnet_id                   = aws_subnet.lab.id
    security_groups             = [aws_security_group.lab.id]
    associate_public_ip_address = true
  }
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_size = 8
      volume_type = "gp3"
      encrypted   = true
    }
  }
  tag_specifications {
    resource_type = "instance"
    tags          = { project = "ninelives", Name = "ninelives-server" }
  }
  tag_specifications {
    resource_type = "volume"
    tags          = { project = "ninelives" }
  }
}

# --- Notices: EventBridge puts AWS's two-minute warning in a queue. ---

resource "aws_sqs_queue" "notices" {
  name                      = "ninelives-notices"
  message_retention_seconds = 600
}

resource "aws_cloudwatch_event_rule" "notices" {
  name = "ninelives-notices"
  event_pattern = jsonencode({
    source      = ["aws.ec2"]
    detail-type = ["EC2 Spot Instance Interruption Warning"]
  })
}

resource "aws_cloudwatch_event_target" "notices" {
  rule = aws_cloudwatch_event_rule.notices.name
  arn  = aws_sqs_queue.notices.arn
}

resource "aws_sqs_queue_policy" "notices" {
  queue_url = aws_sqs_queue.notices.url
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "events.amazonaws.com" }
      Action    = "sqs:SendMessage"
      Resource  = aws_sqs_queue.notices.arn
      Condition = { ArnEquals = { "aws:SourceArn" = aws_cloudwatch_event_rule.notices.arn } }
    }]
  })
}

output "lab" {
  value = {
    region       = var.region
    home         = aws_instance.home.id
    address      = aws_instance.home.public_ip
    subnet       = aws_subnet.lab.id
    image        = nonsensitive(data.aws_ssm_parameter.image.value)
    template     = aws_launch_template.server.id
    queue        = aws_sqs_queue.notices.url
    interruption = aws_fis_experiment_template.interruption.id
  }
}
