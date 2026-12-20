# Alerts (Azure Monitor): the door answering 5xx, fewer door copies running than asked for, the database running out of
# room; and, from the jobs' log lines in Log Analytics, a team past its budget alert level and the price check's drift.
# One action group; alarm_email adds an address (Azure e-mails it a notice that it was added; no confirmation needed).
resource "azurerm_monitor_action_group" "alarms" {
  name                = "${var.name}-alarms"
  resource_group_name = local.rg1
  short_name          = substr(var.name, 0, 12)
  tags                = local.tags
  dynamic "email_receiver" {
    for_each = var.alarm_email == null ? [] : [var.alarm_email]
    content {
      name                    = "alarm-email"
      email_address           = email_receiver.value
      use_common_alert_schema = true
    }
  }
}

resource "azurerm_monitor_metric_alert" "door_5xx" {
  name                = "${var.name}-door-5xx"
  resource_group_name = local.rg1
  scopes              = [azurerm_container_app.door["primary"].id]
  description         = "The door answered 5xx (its own or a model's) more than 10 times in 5 minutes"
  frequency           = "PT1M"
  window_size         = "PT5M"
  severity            = 2
  tags                = local.tags
  criteria {
    metric_namespace = "Microsoft.App/containerApps"
    metric_name      = "Requests"
    aggregation      = "Total"
    operator         = "GreaterThan"
    threshold        = 10
    dimension {
      name     = "statusCodeCategory"
      operator = "Include"
      values   = ["5xx"]
    }
  }
  action {
    action_group_id = azurerm_monitor_action_group.alarms.id
  }
}

resource "azurerm_monitor_metric_alert" "door_unhealthy" {
  name                = "${var.name}-door-replicas"
  resource_group_name = local.rg1
  scopes              = [azurerm_container_app.door["primary"].id]
  description         = "Fewer door copies are running than door_count asks for (a copy failed its health checks)"
  frequency           = "PT1M"
  window_size         = "PT5M"
  severity            = 2
  tags                = local.tags
  criteria {
    metric_namespace = "Microsoft.App/containerApps"
    metric_name      = "Replicas"
    aggregation      = "Minimum"
    operator         = "LessThan"
    threshold        = var.door_count
  }
  action {
    action_group_id = azurerm_monitor_action_group.alarms.id
  }
}

resource "azurerm_monitor_metric_alert" "db_storage" {
  name                = "${var.name}-db-storage"
  resource_group_name = local.rg1
  scopes              = [azurerm_postgresql_flexible_server.this.id]
  description         = "The database has used more than 90% of its storage"
  frequency           = "PT5M"
  window_size         = "PT15M"
  severity            = 2
  tags                = local.tags
  criteria {
    metric_namespace = "Microsoft.DBforPostgreSQL/flexibleServers"
    metric_name      = "storage_percent"
    aggregation      = "Maximum"
    operator         = "GreaterThan"
    threshold        = 90
  }
  action {
    action_group_id = azurerm_monitor_action_group.alarms.id
  }
}

# the jobs' own lines, as the other clouds read them: the budget job writes {"message": "llm budget", "level": ...} per
# team, the price check {"message": "llm price check", "level": "drift"} when the door's cost and the bill differ
locals {
  log_alerts = merge(
    var.budget_alerts ? { budget = {
      text   = "A team is at or past its budget alert level (the hourly budget job)"
      window = "PT1H"
      query  = "ContainerAppConsoleLogs_CL | where ContainerJobName_s == '${var.name}-budgets' | extend l = parse_json(Log_s) | where tostring(l.message) == 'llm budget' and tostring(l.level) != 'ok'"
    } } : {},
    var.price_check ? { price-drift = {
      text   = "The door's own cost differs from the Azure OpenAI bill by more than the price check allows"
      window = "P1D"
      query  = "ContainerAppConsoleLogs_CL | where ContainerJobName_s == '${var.name}-pricecheck' | extend l = parse_json(Log_s) | where tostring(l.message) == 'llm price check' and tostring(l.level) == 'drift'"
    } } : {},
  )
}

resource "azurerm_monitor_scheduled_query_rules_alert_v2" "this" {
  for_each             = local.log_alerts
  name                 = "${var.name}-${each.key}"
  resource_group_name  = local.rg1
  location             = var.region
  scopes               = [azurerm_log_analytics_workspace.this.id]
  description          = each.value.text
  evaluation_frequency = each.value.window
  window_duration      = each.value.window
  severity             = 2
  tags                 = local.tags
  # the table exists once the first job has logged: a rule made on a new platform is not checked against it
  skip_query_validation = true
  criteria {
    query                   = each.value.query
    time_aggregation_method = "Count"
    operator                = "GreaterThan"
    threshold               = 0
  }
  action {
    action_groups = [azurerm_monitor_action_group.alarms.id]
  }
}
