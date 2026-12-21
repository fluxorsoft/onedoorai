# The records, write-once: the eval gate's evidence and the daily admin record, each in its own container with a
# time-based immutability policy (no blob can be changed or deleted before evidence_retention_days, by anyone), in the
# shared resource group so the region groups can go the day a test ends (as the records' buckets on AWS). The policies
# are unlocked unless lock_records says otherwise: locking is a person's choice, after choosing the retention (as
# lock_evidence.sh on Google Cloud), and cannot be undone.
#
# Keeping the words (a team's capture in the settings), as on Google Cloud and AWS: one line per question and per answer,
# for the teams that chose it only. The door writes them to a file the words sidecar ships (onedoorai.words), never to
# its log (which goes to Log Analytics); each team has its own container, its blobs deleted after its capture.days and
# readable by its named readers only (Entra ID object IDs). Nothing here exists unless a team keeps its words.
locals {
  record_containers = merge(var.eval_gate ? { evidence = "evidence" } : {}, var.audit_record ? { audit = "audit" } : {})
  capture_on        = length(module.settings.capture) > 0
  words_readers     = flatten([for t, c in module.settings.capture : [for r in c.readers : { team = t, reader = r }]])
}

resource "azurerm_storage_account" "records" {
  for_each                        = merge(length(local.record_containers) > 0 ? { records = "rec" } : {}, local.capture_on ? { words = "wds" } : {})
  name                            = "${var.name}${each.value}${local.sfx}"
  resource_group_name             = each.key == "records" ? local.rgs : local.rg1
  location                        = var.region
  account_tier                    = "Standard"
  account_replication_type        = "ZRS"
  account_kind                    = "StorageV2"
  https_traffic_only_enabled      = true
  min_tls_version                 = "TLS1_2"
  shared_access_key_enabled       = false # Entra ID only
  allow_nested_items_to_be_public = false
  # the records as on AWS (S3) and Google Cloud (GCS): reached by identity from anywhere (the gate workflow on a
  # GitHub-hosted runner lists and copies the evidence; live test 2026-12-20), Entra ID only, no shared keys, readable by
  # those with a role on it only. Private with data_perimeter (the gate then runs on a runner inside the network). The
  # words account is always private: it holds real questions and answers.
  public_network_access           = each.key == "records" && !var.data_perimeter ? "Enabled" : "Disabled"
  default_to_oauth_authentication = true
  tags                            = local.tags
  blob_properties {
    versioning_enabled = each.key == "records"
    delete_retention_policy {
      days = 7
    }
  }
  dynamic "identity" {
    for_each = local.cmk == null ? [] : [1]
    content {
      type         = "UserAssigned"
      identity_ids = [azurerm_user_assigned_identity.this["data"].id]
    }
  }
  dynamic "customer_managed_key" {
    for_each = local.cmk == null ? [] : [1]
    content {
      key_vault_key_id          = local.cmk
      user_assigned_identity_id = azurerm_user_assigned_identity.this["data"].id
    }
  }
  depends_on = [time_sleep.cmk_rights]
}

resource "azurerm_storage_container" "records" {
  for_each              = local.record_containers
  name                  = each.value
  storage_account_id    = azurerm_storage_account.records["records"].id
  container_access_type = "private"
}

resource "azurerm_storage_container_immutability_policy" "records" {
  for_each                              = local.record_containers
  storage_container_resource_manager_id = azurerm_storage_container.records[each.key].id
  immutability_period_in_days           = var.evidence_retention_days
  protected_append_writes_all_enabled   = false
  locked                                = var.lock_records
}

# ---- the words ------------------------------------------------------------------------------------------------------------------
resource "azurerm_storage_container" "words" {
  for_each              = module.settings.capture
  name                  = "words-${each.key}"
  storage_account_id    = azurerm_storage_account.records["words"].id
  container_access_type = "private"
}

resource "azurerm_storage_management_policy" "words" {
  count              = local.capture_on ? 1 : 0
  storage_account_id = azurerm_storage_account.records["words"].id
  dynamic "rule" {
    for_each = module.settings.capture
    content {
      name    = "words-${rule.key}"
      enabled = true
      filters {
        blob_types   = ["appendBlob", "blockBlob"]
        prefix_match = ["words-${rule.key}/"]
      }
      actions {
        base_blob {
          delete_after_days_since_creation_greater_than = rule.value.days
        }
      }
    }
  }
}

# a team's readers read its own container only
resource "azurerm_role_assignment" "words_readers" {
  for_each             = { for r in local.words_readers : "${r.team}|${r.reader}" => r }
  scope                = azurerm_storage_container.words[each.value.team].id
  role_definition_name = "Storage Blob Data Reader"
  principal_id         = each.value.reader
}
