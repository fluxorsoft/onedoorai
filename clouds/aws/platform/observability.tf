# Alarms (CloudWatch): the door answering 5xx, a door copy unhealthy, the database running out of room; and, from the
# budget job's lines, a team past its alert level. One SNS topic; alarm_email subscribes an address (confirm the email).
resource "aws_sns_topic" "alarms" {
  name = "${var.name}-alarms"
}

resource "aws_sns_topic_subscription" "email" {
  count     = var.alarm_email == null ? 0 : 1
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

resource "aws_cloudwatch_metric_alarm" "door_5xx" {
  alarm_name          = "${var.name}-door-5xx"
  alarm_description   = "The door answered 5xx (its own or a model's) more than 10 times in 5 minutes"
  namespace           = "AWS/ApplicationELB"
  metric_name         = "HTTPCode_Target_5XX_Count"
  dimensions          = { LoadBalancer = aws_lb.this.arn_suffix }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 10
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}

resource "aws_cloudwatch_metric_alarm" "door_unhealthy" {
  alarm_name          = "${var.name}-door-unhealthy"
  alarm_description   = "A door copy failed its health check"
  namespace           = "AWS/ApplicationELB"
  metric_name         = "UnHealthyHostCount"
  dimensions          = { LoadBalancer = aws_lb.this.arn_suffix, TargetGroup = aws_lb_target_group.door.arn_suffix }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 3
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}

resource "aws_cloudwatch_metric_alarm" "db_storage" {
  alarm_name          = "${var.name}-db-storage"
  alarm_description   = "The database has less than 2 GB free"
  namespace           = "AWS/RDS"
  metric_name         = "FreeStorageSpace"
  dimensions          = { DBInstanceIdentifier = aws_db_instance.this.identifier }
  statistic           = "Minimum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 2 * 1024 * 1024 * 1024
  comparison_operator = "LessThanThreshold"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}

# the budget job writes one line per team, {"message": "llm budget", "level": "ok" | "80" | "100"}: a team at 80% or more
resource "aws_cloudwatch_log_metric_filter" "budget" {
  count          = var.budget_alerts ? 1 : 0
  name           = "${var.name}-budget-alert"
  log_group_name = aws_cloudwatch_log_group.this["runner"].name
  pattern        = "{ $.message = \"llm budget\" && $.level != \"ok\" }"
  metric_transformation {
    name      = "BudgetAlerts"
    namespace = "OneDoorAI/${var.name}"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "budget" {
  count               = var.budget_alerts ? 1 : 0
  alarm_name          = "${var.name}-budget"
  alarm_description   = "A team is at or past its budget alert level (the hourly budget job)"
  namespace           = "OneDoorAI/${var.name}"
  metric_name         = "BudgetAlerts"
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}

# the price check's drift: a line with level drift in the runner's log
resource "aws_cloudwatch_log_metric_filter" "price_drift" {
  count          = var.price_check ? 1 : 0
  name           = "${var.name}-price-drift"
  log_group_name = aws_cloudwatch_log_group.this["runner"].name
  pattern        = "{ $.message = \"llm price check\" && $.level = \"drift\" }"
  metric_transformation {
    name      = "PriceDrift"
    namespace = "OneDoorAI"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "price_drift" {
  count               = var.price_check ? 1 : 0
  alarm_name          = "${var.name}-price-drift"
  alarm_description   = "The door's own cost differs from Amazon Bedrock's bill by more than the price check allows"
  namespace           = "OneDoorAI"
  metric_name         = "PriceDrift"
  statistic           = "Sum"
  period              = 86400
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}
