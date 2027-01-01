# What the autopilot may do. It runs on the On-Demand server and uses that server's role.

data "aws_caller_identity" "me" {}

locals {
  ec2 = "arn:aws:ec2:${var.region}:${data.aws_caller_identity.me.account_id}"
}

resource "aws_iam_role" "autopilot" {
  name = "ninelives-autopilot"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "ec2.amazonaws.com" }
    }]
  })
}

resource "aws_iam_instance_profile" "autopilot" {
  name = "ninelives-autopilot"
  role = aws_iam_role.autopilot.name
}

resource "aws_iam_role_policy" "autopilot" {
  name = "autopilot"
  role = aws_iam_role.autopilot.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "Look"
        Effect   = "Allow"
        Action   = ["ec2:DescribeInstances", "ec2:DescribeSpotPriceHistory"]
        Resource = "*"
      },
      {
        Sid      = "ReadNotices"
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage"]
        Resource = aws_sqs_queue.notices.arn
      },
      {
        Sid    = "DestroyOnlyOwnServers"
        Effect = "Allow"
        Action = "ec2:TerminateInstances"
        # Not without the project's tag, and never the server the autopilot itself runs on.
        Resource = "${local.ec2}:instance/*"
        Condition = {
          StringEquals = { "aws:ResourceTag/project" = "ninelives" }
          Null         = { "aws:ResourceTag/home" = "true" }
        }
      },
      {
        Sid      = "OrderSmallTaggedServers"
        Effect   = "Allow"
        Action   = "ec2:RunInstances"
        Resource = "${local.ec2}:instance/*"
        Condition = {
          StringEquals = {
            "aws:RequestTag/project" = "ninelives"
            "ec2:InstanceType"       = "t3.small"
          }
          ArnEquals = { "ec2:LaunchTemplate" = aws_launch_template.server.arn }
        }
      },
      {
        Sid    = "OrderFromTheTemplateOnly"
        Effect = "Allow"
        Action = "ec2:RunInstances"
        Resource = [
          "arn:aws:ec2:${var.region}::image/*",
          "${local.ec2}:launch-template/*", "${local.ec2}:network-interface/*",
          "${local.ec2}:security-group/*", "${local.ec2}:spot-instances-request/*",
          "${local.ec2}:subnet/*", "${local.ec2}:volume/*",
        ]
        Condition = { ArnEquals = { "ec2:LaunchTemplate" = aws_launch_template.server.arn } }
      },
      {
        # Only while ordering. Otherwise it could tag any server and then destroy it.
        Sid       = "TagOnlyNewServers"
        Effect    = "Allow"
        Action    = "ec2:CreateTags"
        Resource  = ["${local.ec2}:instance/*", "${local.ec2}:volume/*"]
        Condition = { StringEquals = { "ec2:CreateAction" = "RunInstances" } }
      },
    ]
  })
}

# --- Fault Injection Service sends a real Spot interruption to the server tagged victim=yes. ---

resource "aws_iam_role" "fis" {
  name = "ninelives-fis"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow", Action = "sts:AssumeRole", Principal = { Service = "fis.amazonaws.com" }
      Condition = { StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.me.account_id } }
    }]
  })
}

resource "aws_iam_role_policy" "fis" {
  name = "interrupt"
  role = aws_iam_role.fis.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "ec2:DescribeInstances", Resource = "*" },
      {
        Effect    = "Allow"
        Action    = "ec2:SendSpotInstanceInterruptions"
        Resource  = "${local.ec2}:instance/*"
        Condition = { StringEquals = { "aws:ResourceTag/project" = "ninelives" } }
      },
    ]
  })
}

resource "aws_fis_experiment_template" "interruption" {
  description = "One real Spot interruption with two minutes of notice"
  role_arn    = aws_iam_role.fis.arn
  stop_condition { source = "none" }
  action {
    name      = "interrupt"
    action_id = "aws:ec2:send-spot-instance-interruptions"
    parameter {
      key   = "durationBeforeInterruption"
      value = "PT2M"
    }
    target {
      key   = "SpotInstances"
      value = "victim"
    }
  }
  target {
    name           = "victim"
    resource_type  = "aws:ec2:spot-instance"
    selection_mode = "COUNT(1)"
    resource_tag {
      key   = "project"
      value = "ninelives"
    }
    resource_tag {
      key   = "victim"
      value = "yes"
    }
    filter {
      path   = "State.Name"
      values = ["running"]
    }
  }
  tags = { Name = "ninelives-interruption" }
}
