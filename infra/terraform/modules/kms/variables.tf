variable "data_key_alias" {
  type        = string
  description = "Alias of the symmetric data-encryption key, e.g. ledgerproof-data."

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,62}$", var.data_key_alias))
    error_message = "data_key_alias must be 3-63 characters: lowercase letters, digits and hyphens, starting with a letter."
  }
}

variable "audit_anchor_signing_key_spec" {
  type        = string
  description = "Asymmetric key spec for signing the daily audit-chain anchor (C-3)."
  default     = "ECC_NIST_P256"

  validation {
    condition     = contains(["ECC_NIST_P256", "ECC_NIST_P384"], var.audit_anchor_signing_key_spec)
    error_message = "audit_anchor_signing_key_spec must be ECC_NIST_P256 or ECC_NIST_P384."
  }
}

variable "rotation_enabled" {
  type        = bool
  description = "Automatic yearly rotation of the data key. Signing keys are not rotated in place: a new anchor key is a new key id, recorded with each anchor."
  default     = true
}
