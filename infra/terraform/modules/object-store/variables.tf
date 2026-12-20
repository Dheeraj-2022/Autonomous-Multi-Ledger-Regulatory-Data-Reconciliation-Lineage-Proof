variable "buckets" {
  type        = set(string)
  description = "Bucket names to create, e.g. ledgerproof-raw."

  validation {
    condition     = length(var.buckets) > 0 && alltrue([for b in var.buckets : can(regex("^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", b))])
    error_message = "buckets must name at least one bucket of 3-63 lowercase letters, digits, dots or hyphens."
  }
}

variable "versioning" {
  type        = bool
  description = "Keep every object version. Object lock requires it."
  default     = true

  validation {
    condition     = var.versioning || !var.object_lock_enabled
    error_message = "versioning cannot be disabled while object_lock_enabled is true."
  }
}

variable "object_lock_enabled" {
  type        = bool
  description = "Write-once-read-many retention on every bucket (I-5: raw evidence is immutable)."
  default     = true
}

variable "retention_days" {
  type        = number
  description = "Default object-lock retention in days. No default: the retention period is a compliance decision."

  validation {
    condition     = var.retention_days >= 1 && floor(var.retention_days) == var.retention_days
    error_message = "retention_days must be a whole number of at least 1."
  }
}

variable "kms_key_id" {
  type        = string
  description = "Customer-managed key for server-side encryption (from the kms module)."

  validation {
    condition     = length(trimspace(var.kms_key_id)) > 0
    error_message = "kms_key_id must not be empty: objects are always encrypted with a customer-managed key."
  }
}
