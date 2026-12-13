variables {
  buckets        = ["ledgerproof-raw"]
  retention_days = 2557
  kms_key_id     = "key-ledgerproof-data"
}

run "accepts_valid_inputs_and_worm_defaults" {
  command = plan
  assert {
    condition     = var.versioning && var.object_lock_enabled
    error_message = "versioning and object lock must default to on"
  }
}

run "rejects_versioning_off_with_object_lock_on" {
  command = plan
  variables {
    versioning = false
  }
  expect_failures = [var.versioning]
}

run "allows_versioning_off_only_without_object_lock" {
  command = plan
  variables {
    versioning          = false
    object_lock_enabled = false
  }
}

run "rejects_no_buckets" {
  command = plan
  variables {
    buckets = []
  }
  expect_failures = [var.buckets]
}

run "rejects_invalid_bucket_name" {
  command = plan
  variables {
    buckets = ["Ledgerproof_Raw"]
  }
  expect_failures = [var.buckets]
}

run "rejects_zero_retention" {
  command = plan
  variables {
    retention_days = 0
  }
  expect_failures = [var.retention_days]
}

run "rejects_missing_kms_key" {
  command = plan
  variables {
    kms_key_id = ""
  }
  expect_failures = [var.kms_key_id]
}
