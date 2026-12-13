variables {
  cluster_version = "1.34"
  node_pools = {
    general = { instance_type = "standard-4", min_size = 2, max_size = 6 }
  }
}

run "accepts_valid_inputs" {
  command = plan
}

run "rejects_bad_version" {
  command = plan
  variables {
    cluster_version = "v1.34.0"
  }
  expect_failures = [var.cluster_version]
}

run "rejects_no_pools" {
  command = plan
  variables {
    node_pools = {}
  }
  expect_failures = [var.node_pools]
}

run "rejects_min_above_max" {
  command = plan
  variables {
    node_pools = {
      general = { instance_type = "standard-4", min_size = 5, max_size = 2 }
    }
  }
  expect_failures = [var.node_pools]
}

run "rejects_zero_max" {
  command = plan
  variables {
    node_pools = {
      general = { instance_type = "standard-4", min_size = 0, max_size = 0 }
    }
  }
  expect_failures = [var.node_pools]
}
