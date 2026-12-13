variable "cluster_version" {
  type        = string
  description = "Kubernetes minor version, e.g. 1.34."

  validation {
    condition     = can(regex("^1\\.[0-9]{2}$", var.cluster_version))
    error_message = "cluster_version must look like 1.NN."
  }
}

variable "node_pools" {
  type = map(object({
    instance_type = string
    min_size      = number
    max_size      = number
  }))
  description = "Node pools by name, each with an instance type and autoscaling bounds."

  validation {
    condition     = length(var.node_pools) > 0
    error_message = "node_pools must define at least one pool."
  }

  validation {
    condition     = alltrue([for p in values(var.node_pools) : p.min_size >= 0 && p.min_size <= p.max_size && p.max_size >= 1 && floor(p.min_size) == p.min_size && floor(p.max_size) == p.max_size])
    error_message = "each node pool needs whole-number sizes with 0 <= min_size <= max_size and max_size >= 1."
  }
}
