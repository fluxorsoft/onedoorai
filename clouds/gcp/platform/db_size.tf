# ---- the database's connections (1.1.6, D10) -------------------------------------------------------------------------
# Two optional settings in size, both unset by default: db_max_connections (the Cloud SQL flag, on the primary and the
# copy) and db_pool_per_instance (each gateway's pool, GATEWAY_SETTINGS database_connection_pool_limit). Unset, nothing
# changes: no flag, the image's pool of 5, and the connection check against db_connections as in 1.1.5.
#
# "About 79 instances a region" in the sizing guide is its assumption (a 400-connection server, 5 connections an
# instance, two regions), not a limit here: the check below is the limit.
locals {
  db_pool  = coalesce(var.size.db_pool_per_instance, 5)
  db_limit = coalesce(var.size.db_max_connections, var.size.db_connections)
  # Google's Cloud SQL flags page (read 2026-12-03): max_connections' default by the memory of the largest instance, GB
  db_tier_gb = (var.size.db_tier == "db-f1-micro" ? 0.6 : var.size.db_tier == "db-g1-small" ? 1.7
  : try(tonumber(regex("^db-custom-[0-9]+-([0-9]+)$", var.size.db_tier)[0]) / 1024, null))
  db_default_connections = local.db_tier_gb == null ? null : (local.db_tier_gb < 1 ? 25 : local.db_tier_gb < 3.75 ? 50
    : local.db_tier_gb < 6 ? 100 : local.db_tier_gb < 7.5 ? 200 : local.db_tier_gb < 15 ? 400 : local.db_tier_gb < 30 ? 500
  : local.db_tier_gb < 60 ? 600 : local.db_tier_gb < 120 ? 800 : 1000)
}

# a warning in every plan where it is set: a change to the flag restarts Cloud SQL and its copy during the apply
check "db_max_connections" {
  assert {
    condition     = var.size.db_max_connections == null
    error_message = "size.db_max_connections is set (${coalesce(var.size.db_max_connections, 0)}): an apply that changes it RESTARTS Cloud SQL and its copy. Schedule it (docs/OPERATIONS.md, \"The database's connections\")."
  }
}

check "db_max_connections_memory" {
  assert {
    condition     = var.size.db_max_connections == null || local.db_default_connections == null || coalesce(var.size.db_max_connections, 0) <= coalesce(local.db_default_connections, 0) * 2
    error_message = "size.db_max_connections (${coalesce(var.size.db_max_connections, 0)}) is more than twice Google's default for ${var.size.db_tier} (${coalesce(local.db_default_connections, 0)}): each connection uses memory; consider a larger db_tier."
  }
}
