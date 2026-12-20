variables {
  instance_class = "db-medium"
  storage_gb     = 100
  kms_key_id     = "key-ledgerproof-data"
}

run "accepts_valid_inputs_and_secure_defaults" {
  command = plan
  assert {
    condition     = var.engine_version == "16" && var.multi_az && var.backup_retention_days == 35
    error_message = "defaults must be Postgres 16, multi-AZ and 35 days of backups"
  }
}

run "rejects_engine_15" {
  command = plan
  variables {
    engine_version = "15"
  }
  expect_failures = [var.engine_version]
}

run "rejects_small_storage" {
  command = plan
  variables {
    storage_gb = 10
  }
  expect_failures = [var.storage_gb]
}

run "rejects_fractional_storage" {
  command = plan
  variables {
    storage_gb = 20.5
  }
  expect_failures = [var.storage_gb]
}

run "rejects_short_backup_retention" {
  command = plan
  variables {
    backup_retention_days = 6
  }
  expect_failures = [var.backup_retention_days]
}

run "rejects_missing_kms_key" {
  command = plan
  variables {
    kms_key_id = " "
  }
  expect_failures = [var.kms_key_id]
}

run "rejects_empty_instance_class" {
  command = plan
  variables {
    instance_class = ""
  }
  expect_failures = [var.instance_class]
}
