variables {
  name               = "ledgerproof-prod"
  cidr_block         = "10.20.0.0/16"
  availability_zones = ["zone-a", "zone-b"]
}

run "accepts_valid_inputs" {
  command = plan
}

run "rejects_bad_name" {
  command = plan
  variables {
    name = "Ledgerproof_Prod"
  }
  expect_failures = [var.name]
}

run "rejects_prefix_outside_16_to_24" {
  command = plan
  variables {
    cidr_block = "10.0.0.0/8"
  }
  expect_failures = [var.cidr_block]
}

run "rejects_invalid_cidr" {
  command = plan
  variables {
    cidr_block = "10.300.0.0/16"
  }
  expect_failures = [var.cidr_block]
}

run "rejects_a_single_zone" {
  command = plan
  variables {
    availability_zones = ["zone-a"]
  }
  expect_failures = [var.availability_zones]
}

run "rejects_duplicate_zones" {
  command = plan
  variables {
    availability_zones = ["zone-a", "zone-a"]
  }
  expect_failures = [var.availability_zones]
}
