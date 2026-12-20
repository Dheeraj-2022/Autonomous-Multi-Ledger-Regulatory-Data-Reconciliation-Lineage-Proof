variables {
  data_key_alias = "ledgerproof-data"
}

run "accepts_valid_inputs_and_secure_defaults" {
  command = plan
  assert {
    condition     = var.audit_anchor_signing_key_spec == "ECC_NIST_P256" && var.rotation_enabled
    error_message = "defaults must be an ECC P-256 anchor key and data-key rotation on"
  }
}

run "rejects_symmetric_anchor_key" {
  command = plan
  variables {
    audit_anchor_signing_key_spec = "SYMMETRIC_DEFAULT"
  }
  expect_failures = [var.audit_anchor_signing_key_spec]
}

run "rejects_bad_alias" {
  command = plan
  variables {
    data_key_alias = "alias/Ledgerproof Data"
  }
  expect_failures = [var.data_key_alias]
}
