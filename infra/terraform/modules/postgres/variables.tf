variable "engine_version" {
  type        = string
  description = "PostgreSQL major version. 16 matches the local stack (ADR-0004)."
  default     = "16"

  validation {
    condition     = can(regex("^1[6-9]$", var.engine_version))
    error_message = "engine_version must be a PostgreSQL major version from 16 to 19."
  }
}

variable "instance_class" {
  type        = string
  description = "Provider-specific instance class (size) of the database server."

  validation {
    condition     = length(trimspace(var.instance_class)) > 0
    error_message = "instance_class must not be empty."
  }
}

variable "storage_gb" {
  type        = number
  description = "Allocated storage in whole GiB."

  validation {
    condition     = var.storage_gb >= 20 && floor(var.storage_gb) == var.storage_gb
    error_message = "storage_gb must be a whole number of at least 20."
  }
}

variable "multi_az" {
  type        = bool
  description = "Run a synchronous standby in a second availability zone."
  default     = true
}

variable "backup_retention_days" {
  type        = number
  description = "Days of automated backups kept for point-in-time recovery."
  default     = 35

  validation {
    condition     = var.backup_retention_days >= 7 && floor(var.backup_retention_days) == var.backup_retention_days
    error_message = "backup_retention_days must be a whole number of at least 7."
  }
}

variable "kms_key_id" {
  type        = string
  description = "Customer-managed key for encryption at rest (from the kms module). Required: there is no unencrypted option."

  validation {
    condition     = length(trimspace(var.kms_key_id)) > 0
    error_message = "kms_key_id must not be empty: storage is always encrypted with a customer-managed key."
  }
}
